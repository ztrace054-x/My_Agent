from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
from threading import Barrier

import pytest

from app.conversation.store import Store


def test_external_lock_and_failed_commit(tmp_path, caplog):
    store = Store(tmp_path / "synthetic")
    chat = store.create()["id"]
    mid, _ = store.reserve(chat, "test", "question", "fixture", "model")
    with closing(sqlite3.connect(store.path)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(sqlite3.OperationalError):
            store.message(mid, timeout=0)
        other.rollback()
        other.execute("BEGIN")
        other.execute("SELECT * FROM chats").fetchall()
        with pytest.raises(sqlite3.OperationalError):
            with store.tx(timeout=0) as db:
                db.execute("UPDATE messages SET text='must roll back'")
        other.rollback()
    assert store.message(mid)["text"] == ""
    assert '"stage":"commit"' in caplog.text and '"stage":"read"' in caplog.text
    assert "must roll back" not in caplog.text


def test_racing_turns_and_snapshots(tmp_path):
    store = Store(tmp_path / "synthetic")
    barrier = Barrier(4, timeout=5)

    def start():
        barrier.wait()
        return store.reserve(chat, "same", "question", "fixture", "model")

    with ThreadPoolExecutor(4) as pool:
        for _ in range(10):
            chat = store.create()["id"]
            futures = [pool.submit(start) for _ in range(4)]
            results = [f.result() for f in futures]
            assert len(set(mid for mid, _ in results)) == sum(new for _, new in results) == 1
            mid = results[0][0]
            with store.tx() as db:
                db.execute("UPDATE messages SET text='ready' WHERE id=?", (mid,))
                assert pool.submit(store.message, mid).result(2)["text"] == ""
            with store._publish(1):
                with pytest.raises(sqlite3.OperationalError):
                    pool.submit(store.message, mid, timeout=0).result(2)
            assert store.finish(mid, "completed")
            assert store.message(mid)["text"] == "ready"


def test_spilled_writer_can_commit_while_poll_waits(tmp_path, monkeypatch):
    """A pager spill takes EXCLUSIVE before Store.tx reaches its commit."""
    from contextlib import contextmanager
    from threading import Event

    store = Store(tmp_path / "spill")
    mid, _ = store.reserve(store.create()["id"], "test", "text", "fixture", "model")
    entered = Event()
    publish = store._publish

    @contextmanager
    def observe(timeout):
        with publish(timeout):
            entered.set()
            yield

    monkeypatch.setattr(store, "_publish", observe)
    with ThreadPoolExecutor(1) as pool:
        with store.tx() as db:
            db.execute("PRAGMA cache_size=3")
            db.execute("PRAGMA cache_spill=1")
            db.execute("UPDATE messages SET text=? WHERE id=?", ("x"*200000, mid))
            with closing(sqlite3.connect(store.path, timeout=0)) as probe:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    probe.execute("SELECT * FROM messages")
            reader = pool.submit(store.message, mid, timeout=1)
            assert entered.wait(2)
        assert reader.result(2)["text"] == "x"*200000


def test_terminal_delete_before_usage_write(tmp_path):
    from app.conversation.usage import Attempt
    store = Store(tmp_path / "delete")
    cid = store.create()["id"]
    mid, _ = store.reserve(cid, "test", "text", "fixture", "model")
    attempt = Attempt()
    store.begin_attempt(mid, attempt, 0)
    store.finish(mid, "completed")
    store.delete(cid)
    store.record_usage(mid, [attempt], 1)
    assert store.task_usage(mid)["attempts"] == []
