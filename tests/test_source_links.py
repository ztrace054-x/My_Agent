"""Only approved synthetic indexes. No source execution or import resolution."""
import hashlib
import json

import pytest

from app.conversation import source_links
from app.conversation.knowledge import Knowledge
from app.conversation.store import Store
from test_reasoning import service, turn  # noqa: F401

PAIRS = [
    ("py", "from .maths import twice as double\ndef invoice(x):\n    return double(x)\n",
     "def twice(x):\n    return x * 2\n"),
    ("js", 'import { twice } from "./maths.js";\nexport function invoice(x) { return twice(x); }\n',
     "export function twice(x) { return x * 2; }\n"),
    ("ts", 'import { twice as double } from "./maths.ts";\nexport function invoice(x: number) { return double(x); }\n',
     "export function twice(x: number) { return x * 2; }\n"),
]


@pytest.mark.parametrize("ext,entry,helper", PAIRS)
def test_static_lookup_at_engine(service, tmp_path, ext, entry, helper):
    engine, provider = service
    for name, body in (("bill", entry), ("maths", helper)):
        path = tmp_path / (name + "." + ext)
        path.write_text(body)
        engine.knowledge.ingest(path, approve=True, share=True, version="7")
    provider.reply = (json.dumps({"status": "supported", "passages": [
        {"citation": "K1", "quote": entry.splitlines()[-1]},
        {"citation": "K2", "quote": helper.rstrip()}]}),)
    shown = turn(engine, engine.store.create()["id"], "/kb invoice")
    prompt, = provider.prompts
    assert str(tmp_path) not in str(prompt.messages)
    primary, extra = json.loads(prompt.knowledge)
    assert primary["body"] == entry and extra["body"] == helper
    assert extra["relation"] == source_links.SIBLING and extra["version"] == "7"
    assert helper.strip() in shown and source_links.SIBLING in shown
    assert hashlib.sha256(helper.encode()).hexdigest() in shown
    size = len(prompt.knowledge.encode())
    for budget, count in ((size, 2), (size - 1, 1)):
        packed = engine.knowledge.context("invoice", compact=True, budget=budget)
        assert len(json.loads(packed)) == count and len(packed.encode()) <= budget
    assert len(json.loads(engine.knowledge.context("invoice", compact=True, limit=1))) == 1
    assert engine.knowledge.context("invoice", compact=True, bundled_only=True) == "[]"


@pytest.mark.parametrize("ext,entry,helper", PAIRS)
def test_same_document_lineage_and_unbound_upload(tmp_path, ext, entry, helper):
    kb = Knowledge(Store(tmp_path / "toy.db").tx, embedder=None)
    caller = entry.split("\n", 1)[1].replace("double", "twice")
    document = caller.ljust(899) + "\n" + helper
    kb.ingest_upload("same." + ext, document.encode(), approve=True, share=True)
    primary, extra = json.loads(kb.context("invoice", compact=True))
    assert extra["source_line_start"] == caller.count("\n") + 2
    assert extra["document"] == primary["document"]
    assert extra["relation"] == source_links.LOCAL
    assert extra["body"] == helper
    kb.ingest_upload("other." + ext, entry.replace("invoice", "receipt").encode(), approve=True, share=True)
    kb.ingest_upload("maths." + ext, helper.encode(), approve=True, share=True)
    row, = json.loads(kb.context("receipt", compact=True))
    assert row["relation"] == source_links.UNRESOLVED


@pytest.mark.parametrize("mode", ["shadow", "comment", "private", "edition", "directory", "duplicate",
                                  "missing", "large", "legacy", "retired", "dynamic", "unversioned"])
def test_no_unproved_link(tmp_path, mode):
    kb = Knowledge(Store(tmp_path / "toy.db").tx, embedder=None)
    _, entry, helper = PAIRS[0]
    if mode == "shadow":
        entry = entry.replace("invoice(x)", "invoice(double)")
    if mode == "comment":
        entry = entry.replace("return double(x)", "return x  # double(x)")
    if mode == "duplicate":
        helper *= 2
    if mode == "large":
        helper += "\n" * 3000 + helper
    if mode == "dynamic":
        entry += "double = other\n"
    version = None if mode == "unversioned" else "7"
    path = tmp_path / "bill.py"
    path.write_text(entry)
    kb.ingest(path, approve=True, share=True, version=version)
    if mode != "missing":
        path = tmp_path / ("other/maths.py" if mode == "directory" else "maths.py")
        path.parent.mkdir(exist_ok=True)
        path.write_text(helper)
        kb.ingest(path, approve=True, share=mode != "private", version="6" if mode == "edition" else version)
        if mode == "retired":
            kb.ingest(path, approve=True, share=False, replace=True, version=version)
        if mode == "legacy":
            with kb.tx() as db:
                db.execute("UPDATE knowledge_chunks SET source_line_edges=NULL")
    row, = json.loads(kb.context("invoice", compact=True))
    assert row["relation"] == source_links.UNRESOLVED
