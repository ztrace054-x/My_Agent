"""A busy duplicate lookup can recover a committed ID, never dispatch a turn."""
from contextlib import closing, contextmanager
import sqlite3
from uuid import uuid4

import pytest

from test_owner_auth import service
from test_public_intelligence import login


@pytest.mark.parametrize("mode", ["existing", "missing", "changed", "persistent", "io"])
def test_lookup_recovery(service, mode, monkeypatch, caplog):
    server, provider, req = service()
    cookie = login(req)
    store = server.engine.store
    cid = store.create()["id"]
    key = str(uuid4())
    text = "synthetic private note"
    mid, _ = store.reserve(cid, key, text, provider.name, provider.model)
    assert store.finish(mid, "completed", text="done")
    original = store.tx
    reads = []

    # The request thread releases the test-only lock after the first read.
    with closing(sqlite3.connect(store.path, check_same_thread=False)) as writer:
        writer.execute("BEGIN EXCLUSIVE")

        @contextmanager
        def simulate(write=True, **options):
            assert not write
            reads.append(1)
            if mode == "io":
                exc = sqlite3.OperationalError("synthetic storage error")
                exc.sqlite_errorcode = sqlite3.SQLITE_IOERR
                raise exc
            try:
                with original(False, **options) as db:
                    yield db
            finally:
                if mode != "persistent":
                    writer.rollback()

        monkeypatch.setattr(store, "tx", simulate)
        payload = dict(text="new" if mode == "changed" else text,
                       request_id=str(uuid4()) if mode == "missing" else key,
                       approved_provider=provider.name, approved_context=True)
        status, _, raw = req("POST", f"conversations/{cid}/messages", payload, cookie)
        if mode == "existing":
            assert status == 202 and mid.encode() in raw
        elif mode == "changed":
            assert status == 409 and b"idempotency_conflict" in raw
        else:
            assert status == 503 and b"storage_unavailable" in raw
        assert len(reads) == (1 if mode == "io" else 2)
    with original(False) as db:
        assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
    assert provider.calls == 0 and text not in caplog.text and key not in caplog.text
