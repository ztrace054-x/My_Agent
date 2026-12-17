"""Explicit synthetic bindings only. No interpreter execution or OS resolution."""
import hashlib
import json

import pytest

from app.conversation import source_links
from app.conversation.knowledge import Knowledge
from app.conversation.store import Store
from test_reasoning import service, turn  # noqa: F401


SOURCES = {
    "py": ("from .measure import twice as scale\ndef parcel(n):\n    return scale(n)\n",
           "def twice(n):\n    return n * 2\n"),
    "js": ('import { twice } from "./measure.js";\nexport function parcel(n) { return twice(n); }\n',
           "export function twice(n) { return n * 2; }\n"),
    "ts": ('import { twice as scale } from "./measure.ts";\nexport function parcel(n: number) { return scale(n); }\n',
           "export function twice(n: number) { return n * 2; }\n"),
}


def association(path, project="private-project-tag", edition="edition-17"):
    return dict(project=project, edition=edition, path=path)


def attach(kb, name, body, path, *, project="private-project-tag", edition="edition-17", share=True):
    ident = kb.ingest_upload(name, body.encode(), approve=True, share=share)
    if path is not None:
        kb.bind_source(ident, association(path, project, edition), None, approve=True)
    return ident


@pytest.mark.parametrize("ext", SOURCES)
def test_bound_uploads_pass_through_wire_and_render(service, ext):
    engine, provider = service
    caller, helper = SOURCES[ext]
    attach(engine.knowledge, f"display-caller.{ext}", caller, f"internal/src/parcel.{ext}")
    attach(engine.knowledge, f"display-helper.{ext}", helper, f"internal/src/measure.{ext}")
    provider.reply = (json.dumps({"status":"supported","passages":[{"citation":"K2","quote":helper.rstrip()}]}),)
    out = turn(engine, engine.store.create()["id"], "/kb parcel")
    prompt, = provider.prompts
    hits = json.loads(prompt.knowledge)
    assert [r["name"] for r in hits] == [f"display-caller.{ext}", f"display-helper.{ext}"]
    assert source_links.BOUND_SIBLING in out
    assert hashlib.sha256(helper.encode()).hexdigest() in out
    assert all(term not in str(prompt.messages) for term in ("private-project-tag", "internal/src", "edition-17"))
    size = len(prompt.knowledge.encode())
    tight = json.loads(engine.knowledge.context("parcel", compact=True, budget=size-1))
    assert len(tight)==1 and tight[0]["source_sha256"]==hits[0]["source_sha256"]


@pytest.mark.parametrize("mode", ["unbound-caller", "unbound-helper", "different-project",
                                 "different-edition", "same-basename-other-directory", "missing",
                                 "sharing-revoked", "metadata-removed", "deleted", "unsupported-helper",
                                 "moved-path", "stale-digest"])
def test_unproved_identity_withholds_sibling(tmp_path, mode):
    kb = Knowledge(Store(tmp_path/"db").tx, embedder=None)
    caller, helper = SOURCES["js"]
    attach(kb, "parcel.js", caller, None if mode=="unbound-caller" else "src/parcel.js")
    if mode!="missing":
        ident = attach(kb, "measure.js", helper if mode!="unsupported-helper"
                       else "export function twice(n) { return n + 01; }\n",
                       None if mode=="unbound-helper" else
                       "other/measure.js" if mode=="same-basename-other-directory" else "src/measure.js",
                       project="other" if mode=="different-project" else "private-project-tag",
                       edition="18" if mode=="different-edition" else "edition-17")
        lookup = next(r for r in kb.list() if r["id"] == ident)
        expected = lookup.get("source_binding", {}).get("revision")
        if mode=="metadata-removed":
            kb.bind_source(ident, None, expected, approve=True)
        if mode=="moved-path":
            kb.bind_source(ident, association("new/measure.js"), expected, approve=True)
        if mode=="deleted":
            kb.delete(ident, approve=True)
        if mode in {"sharing-revoked","stale-digest"}:
            with kb.tx() as db:
                if mode=="sharing-revoked":
                    db.execute("UPDATE knowledge_documents SET share=0 WHERE id=?", (ident,))
                else:
                    db.execute("UPDATE knowledge_documents SET digest=? WHERE id=?", ("0"*64,ident))
    only, = json.loads(kb.context("parcel", compact=True))
    assert only["name"] == "parcel.js"
    assert only["relation"] == source_links.UNRESOLVED


@pytest.mark.parametrize("bad", [
    {"project":"", "edition":"v1", "path":"x.py"},
    {"project":"project", "edition":"", "path":"x.py"},
    {"project":"OWNER/FORWARD", "edition":"v1", "path":"x.py"},
    {"project":"project", "edition":True, "path":"x.py"},
    {"project":"project", "edition":"../v1", "path":"x.py"},
    {"project":"project", "edition":"v1", "path":"/src/x.py"},
    {"project":"project", "edition":"v1", "path":"src/../x.py"},
    {"project":"project", "edition":"v1", "path":"src//x.py"},
    {"project":"project", "edition":"v1", "path":"src/./x.py"},
    {"project":"project", "edition":"v1", "path":"src/x.js"},
    {"project":"project", "edition":"v1", "path":"src/x.py", "share":True},
    {"project":"project", "edition":"v1"},
])
def test_invalid_binding_does_not_change_document(tmp_path, bad):
    kb = Knowledge(Store(tmp_path/"db").tx)
    doc = attach(kb,"base.py","def identity(n):\n    return n\n",None,share=False)
    before,=kb.list()
    with pytest.raises(ValueError):
        kb.bind_source(doc,bad,None,approve=True)
    after,=kb.list()
    assert before == after and "source_binding" not in after and not after["share"]


def test_approval_conflict_stale_revision_atomicity_and_delete(tmp_path):
    kb = Knowledge(Store(tmp_path/"db").tx)
    first = attach(kb,"a.py","def identity(n):\n    return n\n","src/a.py",share=False)
    second = attach(kb,"b.py","def other(n):\n    return n + 1\n","src/b.py")
    by_id=lambda ident: next(row for row in kb.list() if row["id"]==ident)
    before = by_id(second)["source_binding"]
    with pytest.raises(ValueError):
        kb.bind_source(second,association("src/a.py"),before["revision"],approve=False)
    with pytest.raises(ValueError):
        kb.bind_source(second,association("src/a.py"),before["revision"],approve=True)
    assert by_id(second)["source_binding"]==before
    assert by_id(first)["share"]==0
    changed=kb.bind_source(second,association("src/c.py"),before["revision"],approve=True)
    with pytest.raises(ValueError):
        kb.bind_source(second,None,before["revision"],approve=True)
    assert by_id(second)["source_binding"]==changed
    kb.delete(first,approve=True)
    kb.bind_source(second,association("src/a.py"),changed["revision"],approve=True)
    with kb.tx(False) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None
        assert db.execute("SELECT count(*) FROM knowledge_source_bindings").fetchone()[0]==1


def test_existing_database_upgrades_without_inference(tmp_path):
    path=tmp_path/"history.sqlite3"
    store=Store(path)
    kb=Knowledge(store.tx)
    old=attach(kb,"parcel.py",SOURCES["py"][0],None)
    with store.tx() as db:
        db.execute("DROP TABLE knowledge_source_bindings")
    reopened=Knowledge(Store(path).tx)
    assert [r["id"] for r in reopened.list()]==[old]
    assert "source_binding" not in reopened.list()[0]
    assert json.loads(reopened.context("parcel",compact=True))[0]["relation"]==source_links.UNRESOLVED
