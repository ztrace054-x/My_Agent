"""Fault-injected additive schema migration with synthetic historical state."""
from contextlib import closing
from hashlib import sha256
import sqlite3

import pytest

from app.conversation.auth import OwnerAuth, auth_path
from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Store
from test_assessment_lessons import draft, verify
from test_conversation_backup import PASSWORD, seed
from test_security_workspaces import grant


def test_failed_source_migration_rolls_back_and_reopens_history(tmp_path, monkeypatch):
    path, completed, interrupted, token = seed(tmp_path / "historical", workspace=True)
    old_code = tmp_path / "history.py"
    old_code.write_text("# Synthetic delivery logic\ndef history_delivery(total):\n    return total > 500\n")
    store = Store(path)
    live_mid, _ = store.reserve(interrupted, "delayed-fixture", "Synthetic later interruption", "fixture", "mock")
    store.append(live_mid, "Synthetic partial text")
    kb = Knowledge(store.tx)
    document = kb.ingest(old_code, approve=True, share=True, version="v1")
    prior = kb.search("history_delivery total")[0]
    ws = Workspaces(store)
    project = ws.create({"kind": "pentest", "name": "Historical fixture"})["id"]
    target = ws.add(project, "target", {"host": "fixture-history.example"})["id"]
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))
    finding = ws.add(project, "finding", {"target": target, "title": "Fixture design review",
                                          "description": "Synthetic local source observation"})["id"]
    ws.add(project, "evidence", {"finding": finding, "name": "Source", "text": "Synthetic review artifact"})
    verify(ws, project, finding)
    lesson = ws.save_lesson(project, finding, draft(ws, project, finding))
    # Shape the prior schema without rewriting document bytes or adding line mappings.
    with store.tx() as db:
        db.execute("ALTER TABLE model_usage DROP COLUMN task_category")
        db.execute("ALTER TABLE knowledge_chunks DROP COLUMN source_line_edges")
        db.execute("ALTER TABLE knowledge_chunks DROP COLUMN source_line_start")

    connect = sqlite3.connect
    blocked = []

    def interrupted_connect(*args, **kwargs):
        con = connect(*args, **kwargs)

        def deny(action, schema, table, database, trigger):
            if action == sqlite3.SQLITE_ALTER_TABLE and table == "knowledge_chunks":
                blocked.append(table)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        con.set_authorizer(deny)
        return con

    with monkeypatch.context() as isolated:
        isolated.setattr(sqlite3, "connect", interrupted_connect)
        with pytest.raises(sqlite3.DatabaseError):
            Store(path)
    assert blocked == ["knowledge_chunks"]

    # A failure late in the same transaction leaves earlier DDL rolled back.
    with closing(connect(path)) as db:
        assert "task_category" not in {row[1] for row in db.execute("PRAGMA table_info(model_usage)")}
        assert {"source_line_start", "source_line_edges"}.isdisjoint(
            row[1] for row in db.execute("PRAGMA table_info(knowledge_chunks)"))
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT state FROM messages WHERE id=?", (live_mid,)).fetchone() == ("streaming",)

    reopened = Store(path)
    assert reopened.chat(completed)["messages"][-1]["text"] == "Synthetic completed answer"
    assert reopened.chat(interrupted)["messages"][-1]["state"] == "interrupted"
    assert "Synthetic durable preference" in str(Memory(reopened.tx).list())
    assert OwnerAuth(auth_path(path)).valid(token)
    migrated = Knowledge(reopened.tx)
    legacy = migrated.search("history_delivery total")[0]
    assert legacy["body"] == prior["body"] and legacy["chunk_id"] == prior["chunk_id"]
    assert legacy["version"] == "v1" and "source_line_start" not in legacy and "source_sha256" not in legacy
    lookup = Workspaces(reopened).assessment_guidance(
        project, target, {"query": "Review authentication session controls lifetime", "include_lessons": True},
        Memory(reopened.tx), migrated)
    assert [item["id"] for item in lookup["lessons"]["items"]] == [lesson["id"]]

    old_code.write_text("\n# New reviewed requirement\ndef history_delivery(total):\n    return total >= 500\n")
    assert migrated.ingest(old_code, approve=True, share=True, version="v2", replace=True) == document
    fresh = migrated.search("history_delivery total")[0]
    assert fresh["chunk_id"] != prior["chunk_id"] and fresh["version"] == "v2"
    assert fresh["source_line_start"] == 1 and fresh["source_line_edges"] == 0
    assert fresh["source_sha256"] == sha256(old_code.read_bytes()).hexdigest()
