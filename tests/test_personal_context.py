"""Offline multilingual personalization and owner-only provenance contracts."""
import json
from uuid import uuid4

import pytest

from app.conversation.memory import Memory, index_terms
from app.conversation.store import Store
from test_reasoning import service, turn  # noqa: F401


CASES = (
    ("What are my preferences?", ("global-format",)),
    ("আমার পছন্দগুলো কী?", ("global-format",)),
    ("¿Cuáles son mis preferencias?", ("global-format",)),
    ("What are my goals?", ("global-goal",)),
    ("আমার লক্ষ্যগুলো কী? @project:maple", ("maple-goal",)),
    ("¿Cuáles son mis metas? @project:cedar", ("cedar-goal",)),
    ("আমাদের সিদ্ধান্তগুলো কী? @project:maple", ("maple-decision",)),
    ("¿Cuáles son nuestras decisiones? @project:cedar", ("cedar-decision",)),
    ("What are my goals? @project:cedar @project:maple", ()),
    ("Explain Maple's calibration interval @project:maple", ("maple-calibration",)),
    ("weekend tea", ()),
    ("Where is the moon tonight?", ()),
)


def test_independent_multilingual_personal_context_benchmark(tmp_path, monkeypatch):
    monkeypatch.setattr("app.conversation.memory.stamp", lambda: "2090-02-01T00:00:00+00:00")
    store = Store(tmp_path / "fixture.sqlite3")
    memory = Memory(store.tx, embedder=None)
    # Use the shared database shape so the same fixture runs on the baseline.
    records = (
        ("saad", "", "preference", "global-format", "Use numbered examples.", 1, "owner-cli", None),
        ("saad", "", "preference", "inferred", "Weekend tea might suit me.", 1, "owner-inference", None),
        ("saad", "", "preference", "private-format", "Keep some comments offline.", 0, "owner-cli", None),
        ("other", "", "preference", "other", "Another owner stores violet folders.", 1, "owner-cli", None),
        ("saad", "", "goal", "global-goal", "Finish the violin recital.", 1, "owner-cli", None),
        ("saad", "", "goal", "expired", "An old swimming milestone.", 1, "owner-cli", "2089-04-01T00:00:00+00:00"),
        ("saad", "maple", "goal", "maple-goal", "আগামী সপ্তাহে পাঠাগারের সূচি শেষ করো।", 1, "owner-feedback", None),
        ("saad", "cedar", "goal", "cedar-goal", "Publicar el catálogo de semillas.", 1, "owner-cli", None),
        ("saad", "maple", "decision", "maple-decision", "পাঠাগারের তালিকা শনিবারে ছাপাও।", 1, "owner-cli", None),
        ("saad", "cedar", "decision", "cedar-decision", "Usar papel reciclado.", 1, "owner-cli", None),
        ("saad", "maple", "project", "maple-calibration", "Maple calibration interval is three months.", 1, "owner-cli", None),
        ("saad", "", "personal", "generic-decoy", "The public museum label says goals and preferences.", 1, "owner-cli", None),
    )
    timestamp = "2089-06-01T00:00:00+00:00"
    with store.tx() as db:
        for owner, project, kind, topic, text, share, source, expires in records:
            ident = str(uuid4())
            db.execute("""INSERT INTO owner_memories
                (id,owner,project,category,topic,content,normalized,share,source,created,updated,expires,version)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (ident, owner, project, kind, topic, text, text.casefold(), share,
                        source, timestamp, timestamp, expires, 1))
            db.executemany("INSERT INTO memory_terms VALUES(?,?)",
                           ((word, ident) for word in index_terms(text, topic, project)))
    results = []
    byte_count = 0
    for query, want in CASES:
        packed = memory.context(query, [], 3, 1200)
        got = tuple(row["topic"] for row in json.loads(packed or "[]"))
        results.append((query, got, want))
        byte_count += len(packed.encode())
    correct = sum(got == want for _, got, want in results)
    print(json.dumps({"correct": correct, "cases": len(CASES), "memory_bytes": byte_count}))
    assert correct == len(CASES), [(q, got, want) for q, got, want in results if got != want]


def test_inferred_preference_requires_confirmation_and_cannot_be_shared(tmp_path):
    store = Store(tmp_path / "fixture.sqlite3")
    memory = Memory(store.tx, embedder=None)
    fields = ("preference", "", "format", "Illustrated examples may help.")
    with pytest.raises(ValueError, match="Owner confirmation"):
        memory.save(*fields, inferred=True)
    with pytest.raises(ValueError, match="must stay private"):
        memory.save(*fields, confirmed=True, inferred=True, share=True)
    ident = memory.save(*fields, confirmed=True, inferred=True)
    memory.save(*fields, confirmed=True, ident=ident, version=1, feedback=True)
    assert memory.view(ident)["source"] == "owner-inference"
    assert memory.search("illustrated", "")[0]["id"] == ident
    with pytest.raises(ValueError, match="must stay private"):
        memory.save(*fields, confirmed=True, ident=ident, version=2, share=True)
    with store.tx() as db:
        db.execute("UPDATE owner_memories SET share=1 WHERE id=?", (ident,))
    assert memory.search("illustrated", "", shared=True) == []
    memory.save(*fields, confirmed=True, ident=ident, version=2, feedback=True, inferred=False, share=True)
    assert memory.search("illustrated", "", shared=True)[0]["source"] == "owner-feedback"


def test_revision_history_is_metadata_only_and_cascades_on_deletion(tmp_path, monkeypatch):
    store = Store(tmp_path / "fixture.sqlite3")
    memory = Memory(store.tx, embedder=None)
    fields = ("decision", "alder", "format")
    deadline = "2092-01-01T00:00:00+00:00"
    ident = memory.save(*fields, "Use the old release format.", confirmed=True, expires=deadline)
    memory.save(*fields, "Use the current release format.", confirmed=True, ident=ident,
                version=1, feedback=True, share=True)
    assert memory.view(ident)["expires"] == deadline
    monkeypatch.setattr("app.conversation.memory.stamp", lambda: "2093-01-01T00:00:00+00:00")
    assert not memory.search("release", "alder", shared=True)
    history = memory.history(ident)
    assert [(r["revision"], r["source"], r["operation"]) for r in history] == [
        (2, "owner-feedback", "feedback_update"), (1, "owner-cli", "create"),
    ]
    assert all(set(row) == {"revision", "source", "operation", "time"} for row in history)
    with pytest.raises(ValueError, match="Memory not found"):
        Memory(store.tx, owner="other").history(ident)
    memory.save(*fields, "Use the current release format.", confirmed=True, ident=ident, version=2,
                share=True, expires=None)
    assert memory.search("release", "alder", shared=True)[0]["version"] == 3
    assert memory.delete(ident=ident, confirmed=True) == 1
    with pytest.raises(ValueError, match="Memory not found"):
        memory.history(ident)
    with store.tx(False) as db:
        assert db.execute("SELECT count(*) FROM memory_audit WHERE memory = ?", (ident,)).fetchone()[0] == 0
        assert db.execute("SELECT operation FROM memory_audit").fetchone()[0] == "delete"


@pytest.mark.parametrize("entrypoint", ["store", "cli"])
def test_legacy_aggregate_audit_migrates_without_inventing_history(tmp_path, entrypoint):
    from app.conversation.backup import CHAT, verify_database
    from app.conversation.memory_cli import local_memory

    path = tmp_path / "fixture.sqlite3"
    store = Store(path)
    path.chmod(0o600)
    m = Memory(store.tx, embedder=None)
    ident = m.save("personal", "", "format", "Use a narrow table.", confirmed=True)
    with store.tx() as db:
        db.execute("DROP TABLE memory_audit")
        db.execute("""CREATE TABLE memory_audit(id INTEGER PRIMARY KEY,owner TEXT NOT NULL,
                      operation TEXT NOT NULL, affected INTEGER NOT NULL, time TEXT NOT NULL)""")
        db.execute("INSERT INTO memory_audit VALUES(1,'saad','create',1,'2080-01-01')")
    before = verify_database(path, CHAT)["rows"]
    migrated = local_memory(path) if entrypoint == "cli" else Memory(Store(path).tx)
    assert migrated.history(ident) == []
    assert verify_database(path, CHAT)["rows"] == before
    migrated.save("personal", "", "format", "Use concise table columns.", confirmed=True, ident=ident,
                  version=1)
    reopened = Memory(Store(path).tx)
    assert reopened.history(ident)[0]["revision"] == 2


def test_recall_through_chat_reuses_shared_context_with_one_call(service):
    engine, provider = service
    memory = engine.memory
    memory.save("goal", "", "music", "Practice violin every Friday.", confirmed=True, share=True)
    memory.save("goal", "", "draft", "Unshared climbing milestone.", confirmed=True)
    memory.save("preference", "", "format", "May lean toward contrasting colors.", confirmed=True,
                inferred=True)
    assert turn(engine, engine.store.create()["id"], "What are my goals?") == "Synthetic answer"
    prompt, = provider.prompts
    assert [row["topic"] for row in json.loads(prompt.memory)] == ["music"]
    assert "Unshared climbing" not in str(prompt.messages) and "contrasting colors" not in str(prompt.messages)
    assert engine.knowledge.list() == []


def test_local_cli_origin_expiry_and_history(tmp_path, monkeypatch, capsys):
    from app.conversation.memory_cli import main

    path = tmp_path / "fixture.sqlite3"
    Store(path)
    path.chmod(0o600)
    monkeypatch.setattr("getpass.getpass", lambda _: "Prefer brief gallery labels.")

    def run(*args):
        monkeypatch.setattr("sys.argv", ["memory", "--db", str(path), *args])
        main()
        return json.loads(capsys.readouterr().out)

    ident = run("create", "preference", "gallery", "--confirm", "--inferred",
                "--expires", "2095-01-01T00:00:00+00:00")
    first = run("view", ident)
    assert first["source"] == "owner-inference" and not first["share"]
    run("feedback-update", ident, "--version", "1", "--confirm", "--explicit", "--share-with-model")
    second = run("view", ident)
    assert second["source"] == "owner-feedback" and second["expires"] == first["expires"]
    run("update", ident, "--version", "2", "--confirm", "--clear-expiry")
    third = run("view", ident)
    assert third["expires"] is None and not third["share"]
    assert [row["revision"] for row in run("history", ident, "--limit", "2")] == [3, 2]
