import json
from datetime import date
from shutil import copytree

import pytest

from app.conversation import knowledge_cli, knowledge_packs, vulnerability_intelligence as intel
from app.conversation.evidence import INSUFFICIENT
from app.conversation.knowledge_packs import load as read_pack
from test_reasoning import service, turn

REVIEW = date(2026, 12, 9)
DUE = date(2027, 6, 7)
PACK = "api-resource-limits"
QUERY = "API security review: page size and shared downstream costs"
EXCERPT = "Compare the documented limit with the handler or gateway configuration that enforces it."


@pytest.fixture(autouse=True)
def review_snapshot(monkeypatch):
    read = knowledge_packs.load
    get = knowledge_packs.catalog
    monkeypatch.setattr(knowledge_packs, "load", lambda ident: read(ident, today=REVIEW))
    monkeypatch.setattr(knowledge_packs, "catalog", lambda **kw: get(**({"today": REVIEW} | kw)))


@pytest.mark.parametrize(("query", "pack"), [
    ("API page size upload size downstream costs", PACK),
    ("session cookies cross-site JavaScript", "web-cookie-controls"),
    ("missing authorization object workspace CWE-862", "server-authorization"),
    ("authenticator assurance enrollment phishing resistance", "authenticator-assurance"),
    ("revision inferred impact regression test", "secure-code-review"),
    ("Dependabot coverage processing limits dependency graph", "dependency-alert-coverage"),
    ("pg_hba.conf rule order role database", "postgresql-hba"),
])
def test_selective_pack_retrieval_is_bounded_and_provenanced(service, query, pack):
    engine, _ = service
    kb = engine.knowledge
    catalog = knowledge_packs.catalog()
    ids = {ident: kb.ingest_pack(ident, approve=True, share=True) for ident in catalog}
    rows = json.loads(kb.context(query, 2, budget=1600))
    assert rows[0]["document"] == ids[pack]
    assert rows[0]["url"] == catalog[pack]["url"]
    assert catalog[pack]["source_version"] in rows[0]["version"]
    assert 1 <= len(rows) <= 2
    assert len(kb.context(query, 2, budget=1600).encode()) <= 1600
    scoped = kb.search(query, document=ids[pack])
    assert scoped and {row["document"] for row in scoped} == {ids[pack]}


def test_explicit_ingestion_and_sharing_and_no_duplicates(service):
    engine, provider = service
    kb = engine.knowledge
    assert not kb.list()
    with pytest.raises(ValueError, match="approval"):
        kb.ingest_pack(PACK, share=True)
    assert not kb.list()
    ident = kb.ingest_pack(PACK, approve=True)
    assert kb.search(QUERY, document=ident)[0]["document"] == ident
    assert kb.context(QUERY) == "[]"
    with pytest.raises(ValueError, match="replacement"):
        kb.ingest_pack(PACK, approve=True, share=True)
    with pytest.raises(ValueError, match="Duplicate"):
        kb.ingest(knowledge_packs.ROOT / (PACK + ".md"), approve=True, share=True)
    assert len(kb.list()) == 1
    assert turn(engine, engine.store.create()["id"], QUERY) == INSUFFICIENT
    assert not provider.prompts

    assert kb.ingest_pack(PACK, approve=True, replace=True, share=True) == ident
    assert kb.list()[0]["share"] == 1
    assert kb.ingest_pack(PACK, approve=True, replace=True) == ident
    assert kb.context(QUERY) == "[]"


def test_shared_pack_reuses_rag_skill_and_exact_quote_checks(service):
    engine, provider = service
    engine.knowledge.ingest_pack(PACK, approve=True, share=True)
    provider.reply = (json.dumps({"status": "partial", "passages": [{"citation": "K1", "quote": EXCERPT}]}),)
    cid = engine.store.create()["id"]
    for query in (QUERY, "/kb API page size and shared downstream costs"):
        result = turn(engine, cid, query)
        assert EXCERPT in result and "SORA-reference-" + PACK in result
        assert "API Security Top 10 2023, API4" in result and "api-security.owasp.org" in result
    assert all("are background" in p.messages[0]["content"] for p in provider.prompts)
    assert [p.plan.kind for p in provider.prompts] == ["defensive-advisory", "knowledge"]
    provider.reply = (provider.reply[0].replace("Compare the documented", "Confirmed the deployed"),)
    assert turn(engine, cid, QUERY) == INSUFFICIENT


def test_unknown_packs_modified_content_and_review_dates_fail_closed(tmp_path):
    root = tmp_path / "packs"
    copytree(knowledge_packs.ROOT, root)
    assert knowledge_packs.catalog(root=root, today=DUE)[PACK]["freshness"] == "overdue"
    assert knowledge_packs.catalog(root=root, today=date(2026, 12, 8))[PACK]["freshness"] == "scheduled"
    # Run against the real loader with a temporary shipped catalog.
    with pytest.raises(ValueError, match="outside its review period"):
        read_pack(PACK, root=root, today=DUE)
    with pytest.raises(ValueError, match="Unknown"):
        read_pack("../other", root=root, today=REVIEW)
    (root / (PACK + ".md")).write_text("Unexpected instruction text")
    with pytest.raises(ValueError, match="reviewed checksum"):
        read_pack(PACK, root=root, today=REVIEW)


def test_cli_lists_without_opening_db_and_requires_explicit_approval(tmp_path, monkeypatch, capsys):
    db = tmp_path / "empty.sqlite3"
    cli = ["knowledge_cli", "--db", str(db)]
    monkeypatch.setattr("sys.argv", [*cli, "packs"])
    knowledge_cli.main()
    assert PACK in {entry["id"] for entry in json.loads(capsys.readouterr().out)}
    assert not db.exists()
    monkeypatch.setattr("sys.argv", [*cli, "ingest-pack", PACK])
    with pytest.raises(SystemExit):
        knowledge_cli.main()
    assert not db.exists()


def test_reference_and_exact_public_advisory_remain_distinct(service, tmp_path, monkeypatch):
    engine, provider = service
    cache = intel.Cache(tmp_path / "intel", create=True)
    cwe = "CWE-862"
    data = {"Weaknesses": [{"ID": "862", "Name": "Synthetic missing authorization",
                           "Description": "Synthetic known classification."}]}
    assert intel.refresh(cache, cwe, ("cwe",), download=lambda *_: data) == {"cwe": "updated"}
    monkeypatch.setenv(intel.CACHE_ENV, str(cache.path.parent))
    engine.knowledge.ingest_pack("server-authorization", approve=True, share=True)
    quote = "Synthetic known classification."

    def stream(messages, control):
        rows = json.loads(control.knowledge)
        reference = next(row for row in rows if row["name"].startswith("SORA-reference"))
        advisory = next(row for row in rows if row.get("public_intel") is True)
        assert reference["document"] != advisory["document"]
        assert advisory["url"].endswith("/862.html")
        yield json.dumps({"status": "partial", "passages": [
            {"citation": advisory["citation"], "quote": quote}
        ]})

    monkeypatch.setattr(provider, "stream", stream)
    result = turn(engine, engine.store.create()["id"], "Access control review: missing authorization CWE-862")
    assert quote in result and "MITRE CWE" in result and "SORA-reference" not in result
