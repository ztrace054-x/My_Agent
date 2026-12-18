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
