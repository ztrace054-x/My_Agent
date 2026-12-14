import json
from datetime import date
from shutil import copytree

import pytest

from app.conversation import knowledge_cli, knowledge_packs, vulnerability_intelligence as intel
from app.conversation.evidence import INSUFFICIENT
from app.conversation.knowledge_packs import load as read_pack
from test_reasoning import service, turn

REVIEW = date(2026, 12, 14)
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


def test_indexed_pack_expiry_filters_model_and_owner_search(service, monkeypatch):
    engine, provider = service
    kb = engine.knowledge
    query = "API page size and shared downstream costs"
    ident = kb.ingest_pack(PACK, approve=True, share=True)
    assert kb.search(query, document=ident)
    catalog = knowledge_packs.catalog
    monkeypatch.setattr(knowledge_packs, "catalog", lambda **_: catalog(today=DUE))
    assert kb.context(query) == "[]"
    assert kb.search(query, document=ident) == []
    assert turn(engine, engine.store.create()["id"], "/kb " + query) == INSUFFICIENT
    assert not provider.prompts
    row, = kb.list()
    assert row["id"] == ident and row["lifecycle"] == "overdue"
    assert row["share"] == 1  # Stored approval, not current eligibility.
    normal = kb.ingest_upload("manual.md", b"API page size and shared downstream costs.",
                              approve=True, share=True)
    assert kb.search(query, limit=1)[0]["document"] == normal


def test_pack_replacements_preserve_provenance_without_rebuilding_identical_chunks(
        service, tmp_path, monkeypatch):
    from hashlib import sha256

    engine, _ = service
    kb = engine.knowledge
    root = tmp_path / "catalog"
    copytree(knowledge_packs.ROOT, root)
    catalog = knowledge_packs.catalog
    monkeypatch.setattr(knowledge_packs, "catalog", lambda **kw: catalog(**(kw | {"root": root})))
    monkeypatch.setattr(knowledge_packs, "load", lambda ident: read_pack(ident, root=root, today=REVIEW))
    ident = kb.ingest_pack(PACK, approve=True, share=True)
    original = kb.search(QUERY, document=ident)[0]
    rows_before = kb.list()
    with engine.store.tx() as db:
        for op in ("INSERT", "DELETE", "UPDATE"):
            db.execute(f"""CREATE TRIGGER assert_no_chunk_{op} BEFORE {op} ON knowledge_chunks
                BEGIN SELECT RAISE(ABORT, 'unexpected chunk write'); END""")
    assert kb.ingest_pack(PACK, approve=True, share=True, replace=True) == ident
    assert kb.list() == rows_before  # Replay updates neither chunks nor metadata.
    assert kb.ingest_pack(PACK, approve=True, replace=True) == ident
    assert kb.search(QUERY, document=ident)[0]["chunk_id"] == original["chunk_id"]
    assert kb.context(QUERY) == "[]"

    path = root / "catalog.json"
    entries = json.loads(path.read_text())
    entry = next(row for row in entries if row["id"] == PACK)
    entry["revision"] = "2.0.0"
    path.write_text(json.dumps(entries))
    assert kb.search(QUERY, document=ident) == []
    assert kb.list()[0]["lifecycle"] == "superseded"
    assert kb.ingest_pack(PACK, approve=True, share=True, replace=True) == ident
    old_revision = kb.search(QUERY, document=ident)[0]
    assert old_revision["chunk_id"] == original["chunk_id"]
    assert "notes 2.0.0" in old_revision["version"]

    with engine.store.tx() as db:
        for op in ("INSERT", "DELETE", "UPDATE"):
            db.execute(f"DROP TRIGGER assert_no_chunk_{op}")
    updated = (root / (PACK + ".md")).read_bytes().replace(
        b"Compare the documented limit", b"Review the documented limit")
    (root / (PACK + ".md")).write_bytes(updated)
    entry["revision"], entry["sha256"] = "2.1.0", sha256(updated).hexdigest()
    path.write_text(json.dumps(entries))
    assert kb.context(QUERY) == "[]"
    assert kb.ingest_pack(PACK, approve=True, share=True, replace=True) == ident
    current = kb.search(QUERY, document=ident)[0]
    assert current["chunk_id"] != old_revision["chunk_id"]
    assert "Review the documented limit" in current["body"]
    assert "notes 2.1.0" in current["version"]


def test_pack_retirement_is_snapshot_bound_and_retains_rows(service, monkeypatch, capsys):
    engine, provider = service
    kb = engine.knowledge
    ident = kb.ingest_pack(PACK, approve=True, share=True)
    old = kb.list()[0]
    with pytest.raises(ValueError, match="approval"):
        kb.retire_pack(ident, expected_snapshot=old["retirement_snapshot"])
    kb.ingest_pack(PACK, approve=True, replace=True)
    with pytest.raises(ValueError, match="changed"):
        kb.retire_pack(ident, approve=True, expected_snapshot=old["retirement_snapshot"])
    reviewed = kb.list()[0]
    # The server normally opens owner-only DB files; this fixture uses Store directly.
    engine.store.path.chmod(0o600)
    cli = ["knowledge_cli", "--db", str(engine.store.path), "retire-pack", ident,
           "--snapshot", reviewed["retirement_snapshot"]]
    monkeypatch.setattr("sys.argv", cli)
    with pytest.raises(SystemExit):
        knowledge_cli.main()
    assert kb.search(QUERY, document=ident)
    with engine.store.tx(False) as db:
        before = db.execute("SELECT id,body FROM knowledge_chunks WHERE document=?", (ident,)).fetchall()
    monkeypatch.setattr("sys.argv", [*cli, "--approve"])
    knowledge_cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["id"] == ident and result["retired_at"]
    assert kb.list()[0]["lifecycle"] == "retired"
    from app.conversation import backup
    assert backup.verify_database(engine.store.path, backup.CHAT)["rows"]["knowledge_pack_retirements"] == 1
    assert kb.search(QUERY, document=ident) == []
    assert turn(engine, engine.store.create()["id"], QUERY) == INSUFFICIENT
    assert not provider.prompts
    with engine.store.tx(False) as db:
        assert db.execute("SELECT id,body FROM knowledge_chunks WHERE document=?", (ident,)).fetchall() == before
    with pytest.raises(ValueError, match="replacement"):
        kb.ingest_pack(PACK, approve=True)
    assert kb.ingest_pack(PACK, approve=True, replace=True) == ident
    assert kb.search(QUERY, document=ident)
    assert kb.context(QUERY) == "[]"  # Reactivation does not implicitly share.


def test_pack_lifecycle_filters_semantic_input_and_invalid_catalog(service, monkeypatch):
    engine, _ = service
    kb = engine.knowledge
    ident = kb.ingest_pack(PACK, approve=True, share=True)
    normal = kb.ingest_upload("notes.md", b"Ordinary local review notes.", approve=True, share=True)
    inputs = []

    class Embedding:
        def embed(self, text):
            inputs.append(text)
            return [1, 0]

    kb.embedder = Embedding()
    catalog = knowledge_packs.catalog
    monkeypatch.setattr(knowledge_packs, "catalog", lambda **_: catalog(today=DUE))
    assert [r["document"] for r in kb.search("unmatched", shared=True)] == [normal]
    assert not any(EXCERPT in item for item in inputs)
    assert kb.search("unmatched", document=ident) == []

    def invalid(**_):
        raise ValueError("invalid fixture catalog")

    monkeypatch.setattr(knowledge_packs, "catalog", invalid)
    assert [r["document"] for r in kb.search("unmatched", shared=True)] == [normal]
    assert next(row for row in kb.list() if row["id"] == ident)["lifecycle"] == "unavailable"


def test_retirement_schema_counts_are_optional_for_legacy_backups(service):
    from app.conversation import backup

    engine, _ = service
    engine.store.path.chmod(0o600)
    assert backup.verify_database(engine.store.path, backup.CHAT)["rows"]["knowledge_pack_retirements"] == 0
    with engine.store.tx() as db:
        db.execute("DROP TABLE knowledge_pack_retirements")
    assert "knowledge_pack_retirements" not in backup.verify_database(engine.store.path, backup.CHAT)["rows"]
