"""Exercise the actual local index, API authorization and partial recovery."""
import json
from datetime import date
from unittest.mock import Mock

import pytest

from app.conversation import knowledge_packs as packs
from app.conversation.knowledge import Knowledge
from app.conversation.public_intelligence import crossref_record, npm_record
from app.conversation.store import Store
from test_owner_auth import PASSWORD, service


@pytest.fixture(autouse=True)
def review_date(monkeypatch):
    read = packs.catalog
    monkeypatch.setattr(packs, "catalog", lambda **kw: read(**(kw | {"today": date(2026, 12, 14)})))


def sync(kb, ids):
    plan = kb.sync_packs(ids)
    return kb.sync_packs(ids, approve=True, snapshot=plan["snapshot"])


def test_sync_retry_restart_and_retirement(tmp_path, monkeypatch):
    path = tmp_path / "db"
    kb = Knowledge(Store(path).tx)
    ids = ["queue", "tasks"]
    read = packs.read_reviewed
    def broken(entry):
        if entry["id"] == "tasks":
            raise ValueError("Interrupted import")
        return read(entry)
    monkeypatch.setattr(packs, "read_reviewed", broken)
    assert sync(kb, ids)["failed"] == 1
    kb = Knowledge(Store(path).tx)
    first, = kb.list()
    spy = Mock(wraps=read)
    monkeypatch.setattr(packs, "read_reviewed", spy)
    assert sync(kb, ids)["failed"] == 0 and spy.call_count == 1
    before = kb.list()
    assert first in before and len(before) == 2
    assert kb.context("asyncio QueueFull") == "[]"
    assert sync(kb, ids)["failed"] == 0 and spy.call_count == 1 and kb.list() == before
    kb.retire_pack(first["id"], approve=True, expected_snapshot=first["retirement_snapshot"])
    assert sync(kb, ids)["results"][0]["status"] == "retired"
    assert not kb.search("QueueFull")
    kb.delete(first["id"], approve=True)
    assert not kb.search("QueueFull") and len(kb.list()) == 1


def test_changed_selection_or_snapshot_is_rejected(tmp_path, monkeypatch):
    kb = Knowledge(Store(tmp_path / "db").tx)
    plan = kb.sync_packs(["tasks"])
    with pytest.raises(ValueError):
        kb.sync_packs(["tasks", "queue"], approve=True, snapshot=plan["snapshot"])
    assert not kb.list()
    assert not sync(kb, ["tasks"])["failed"]
    original, = kb.list()
    catalog = packs.catalog()
    catalog["tasks"]["revision"] = "2.0.0"
    monkeypatch.setattr(packs, "catalog", lambda: catalog)
    assert not kb.search("TaskGroup")
    assert sync(kb, ["tasks"])["results"][0]["status"] == "indexed-local"
    current, = kb.list()
    assert original["id"] == current["id"] and "2.0.0" in current["version"]
    del catalog["tasks"]
    assert kb.list()[0]["lifecycle"] == "unavailable" and not kb.search("TaskGroup")


def test_authenticated_sync_and_brief(service):
    _, model, request = service()
    ids = ["hangs", "fixture"]
    assert request("POST", "kb/sync", {"ids": ids})[0] == 401
    _, cookie, _ = request("POST", "auth/login", {"password": PASSWORD})
    def post(action, body, expected=200):
        status, _, result = request("POST", "kb/"+action, body, cookie)
        assert status == expected
        return json.loads(result)
    plan = post("sync", {"ids": ids})
    post("sync", {"ids": ids, "snapshot": plan["snapshot"], "approve": False}, 400)
    approved = {"ids": ids, "snapshot": plan["snapshot"], "approve": True}
    assert post("sync", approved)["failed"] == 0
    post("sync", approved, 400)
    post("brief", {"topics": ["one"]}, 400)
    result = post("brief", {"topics": ["unittest cleanup and faulthandler hangs","faulthandler hangs","unlistedquasar"]})
    assert len(result["evidence"]) == 2
    a,b,c = result["sections"]
    assert len(a["citations"]) == 2 and set(b["citations"]) < set(a["citations"]) and not c["citations"]
    assert not model.calls


def test_connector_details_are_bounded_and_optional():
    package = {"name":"typescript", "version":"5.0.0", "engines":{"node":">=16.20.0"}}
    assert npm_record(package, "typescript")[0]["declared_node"] == ">=16.20.0"
    package["engines"]["node"] = "not a version"
    assert "declared_node" not in npm_record(package, "typescript")[0]
    doi = "10.1000/example"
    assert crossref_record({"message":{"DOI":doi,"container-title":["Test journal"]}},doi)[0]["venue"] == "Test journal"


def test_twelve_guided_workflows_require_current_approved_sources(tmp_path):
    from app.conversation.knowledge import GUIDES
    kb = Knowledge(Store(tmp_path / "guided").tx)
    ids = sorted({key for steps in GUIDES.values() for key, _, _ in steps})
    kb.ingest_upload("queue.md", b"asyncio QueueFull spoof", approve=True)
    assert not kb.guide("QueueFull and stream stalls")["evidence"]
    assert sync(kb, ids)["failed"] == 0
    assert len(GUIDES) == 12
    for name, steps in GUIDES.items():
        report = kb.guide(name)
        assert len(report["evidence"]) == len(steps), name
        for i, (key, query, check) in enumerate(steps):
            item = report["sections"][i]
            row = report["evidence"][i]
            source, raw = packs.load(key)
            assert item["check"] == check and item["topic"] == query
            assert item["citations"] == [row["citation"]] == [f"K{i+1}"]
            assert row["url"] == source["url"] and row["version"] == packs.indexed_version(source)
            assert row["body"].encode() in raw
    queue = next(row for row in kb.list() if row["source"] == "sora-pack:queue")
    kb.retire_pack(queue["id"], approve=True, expected_snapshot=queue["retirement_snapshot"])
    section = kb.guide("QueueFull and stream stalls")["sections"][0]
    assert section["missing"] == "queue" and "check" not in section


def test_reference_ranking_keeps_the_second_topic_and_specific_page(tmp_path):
    kb = Knowledge(Store(tmp_path / "index").tx)
    for key in ["mock", "autospec", "mcp-init", "mcp-cancel", "cursor"]:
        kb.ingest_pack(key, approve=True, share=True)
    pair = json.loads(kb.context("Python mock patch namespace and autospec signatures"))
    assert {row["name"] for row in pair} == {"SORA-reference-mock.md", "SORA-reference-autospec.md"}
    assert kb.search("How does an MCP client fetch the next page?")[0]["name"] == "SORA-reference-cursor.md"


def test_cached_manifest_isolated_from_callers_and_same_size_edits(tmp_path):
    manifest = tmp_path / "catalog.json"
    raw = (packs.ROOT / manifest.name).read_bytes()
    manifest.write_bytes(raw)
    packs.catalog(root=tmp_path)["queue"]["freshness"] = "invalid"
    assert packs.catalog(root=tmp_path)["queue"]["freshness"] == "reviewed"
    manifest.write_bytes(raw.replace(b"docs.python.org", b"docs.python.net"))
    with pytest.raises(ValueError):
        packs.catalog(root=tmp_path)


def test_failed_replacement_and_changed_index_never_overwrite(tmp_path, monkeypatch):
    kb = Knowledge(Store(tmp_path / "state").tx)
    ids = ["fixture"]
    assert sync(kb, ids)["failed"] == 0
    before, = kb.list()
    catalog = packs.catalog()
    catalog["fixture"]["sha256"] = "0" * 64
    monkeypatch.setattr(packs, "catalog", lambda: catalog)
    assert sync(kb, ids)["failed"] == 1
    row, = kb.list()
    assert row["digest"] == before["digest"] and row["lifecycle"] == "superseded"
    assert not kb.search("unittest cleanup")
    snapshot = kb.sync_packs(ids)["snapshot"]
    kb.retire_pack(row["id"], approve=True, expected_snapshot=row["retirement_snapshot"])
    with pytest.raises(ValueError):
        kb.sync_packs(ids, approve=True, snapshot=snapshot)
    assert kb.list()[0]["lifecycle"] == "retired"


def test_brief_diversity_preserves_case_sensitive_conflicts_and_missing_topics(tmp_path):
    kb = Knowledge(Store(tmp_path / "index").tx, embedder=None)
    kb.ingest_upload("notes.md", b"Set CacheMode to Strict for release", approve=True)
    kb.ingest_upload("app.md", b"# First\nCacheMode strict\n# Second\nCacheMode strict", approve=True)
    result = kb.brief(["CacheMode strict", "unlistedquasar"])
    assert result["sections"][0]["citations"] == ["K1", "K2"]
    assert result["sections"][1]["citations"] == []
    assert {r["name"] for r in result["evidence"]} == {"notes.md", "app.md"}
    kb.ingest_upload("flags.py", b"CacheMode = Strict", approve=True, share=True)
    kb.ingest_upload("other.py", b"cachemode = strict", approve=True, share=True)
    rows = json.loads(kb.context("CacheMode strict"))
    assert {r["body"] for r in rows} == {"CacheMode = Strict", "cachemode = strict"}


def test_local_source_replacement_does_not_reassign_a_live_citation(tmp_path):
    kb = Knowledge(Store(tmp_path / "index").tx)
    path = tmp_path / "readme.md"
    path.write_text("Документ Bengali বাংলা পরীক্ষা oldmarker")
    ident = kb.ingest(path, approve=True, share=True)
    original, = kb.search("বাংলা পরীক্ষা")
    path.write_text("Bengali বাংলা পরীক্ষা newmarker")
    assert kb.ingest(path, approve=True, replace=True) == ident
    updated, = kb.search("বাংলা পরীক্ষা")
    assert updated["chunk_id"] != original["chunk_id"]
    assert not kb.search("oldmarker")
    assert kb.context("newmarker") == "[]"
