"""Process-level tests for the shared checkpoint transaction boundary."""
import multiprocessing
import os
from contextlib import contextmanager

import pytest

from app.security.audit import ApprovalAudit, AuditError
from app.security.checkpoint import CheckpointAudit
from app.security import checkpoint


@pytest.fixture
def stores(tmp_path):
    db = tmp_path / "live.db"
    ApprovalAudit(db).record("initial", {})
    audit = CheckpointAudit(db, tmp_path / "anchor.json")
    audit.enroll()
    copy = tmp_path / "copy.db"
    audit.copy_verified(copy)
    return audit, copy


def worker(db, anchor, action, ready, proceed, result, destination=None):
    class PausedAudit(CheckpointAudit):
        def append(self, *args):
            ready.set()
            if not proceed.wait(15):
                raise RuntimeError("Test writer timed out")
            return super().append(*args)

    audit = (PausedAudit if action == "paused-write" else CheckpointAudit)(db, anchor)
    try:
        if action == "hold":
            with audit.transaction():
                ready.set()
                proceed.wait(15)
        else:
            if action != "paused-write":
                ready.set()
                if not proceed.wait(15):
                    raise RuntimeError("Test worker timed out")
            if action == "copy":
                audit.copy_verified(destination)
            else:
                audit.record("worker", {})
        result.put("ok")
    except AuditError as error:
        result.put(str(error))


@contextmanager
def child(ctx, db, anchor, action, proceed, destination=None):
    ready, result = ctx.Event(), ctx.Queue()
    process = ctx.Process(target=worker, args=(db, anchor, action, ready, proceed, result, destination))
    process.start()
    try:
        assert ready.wait(10)
        yield process, result
    finally:
        if process.is_alive():
            process.kill()
        process.join(10)
        result.close()


def test_two_database_copies_only_one_advances(stores):
    audit, copy = stores
    ctx = multiprocessing.get_context("spawn")
    start = ctx.Event()
    with child(ctx, audit.path, audit.checkpoint, "write", start) as (_, first):
        with child(ctx, copy, audit.checkpoint, "write", start) as (_, second):
            start.set()
            results = [first.get(timeout=10), second.get(timeout=10)]
    assert sorted(results) == ["Audit checkpoint mismatch", "ok"]
    winning_path = audit.path if results[0] == "ok" else copy
    losing_path = copy if results[0] == "ok" else audit.path
    assert CheckpointAudit(winning_path, audit.checkpoint).verify() == 2
    assert ApprovalAudit(losing_path).verify() == 1


@pytest.mark.parametrize("recover", [False, True], ids=["live-backup", "recovery-from-copy"])
def test_copy_waits_for_writer(stores, tmp_path, recover):
    audit, copy = stores
    ctx = multiprocessing.get_context("spawn")
    release, start = ctx.Event(), ctx.Event()
    start.set()
    destination = tmp_path / "output.db"
    with child(ctx, audit.path, audit.checkpoint, "paused-write", release) as (_, writer):
        with child(ctx, copy if recover else audit.path, audit.checkpoint,
                   "copy", start, destination) as (_, result):
            # A separate SQLite file would not otherwise contend with the writer.
            from queue import Empty
            with pytest.raises(Empty):
                result.get(timeout=0.2)
            release.set()
            assert writer.get(timeout=10) == "ok"
            assert result.get(timeout=10) == ("Audit checkpoint mismatch" if recover else "ok")
    if recover:
        assert not destination.exists()
    else:
        assert CheckpointAudit(destination, audit.checkpoint).verify() == 2


def test_lock_released_when_process_is_killed(stores):
    audit, _ = stores
    ctx = multiprocessing.get_context("spawn")
    with child(ctx, audit.path, audit.checkpoint, "hold", ctx.Event()) as (process, _):
        process.kill()
        process.join(10)
        assert process.exitcode is not None
    start = ctx.Event()
    start.set()
    with child(ctx, audit.path, audit.checkpoint, "write", start) as (_, result):
        assert result.get(timeout=10) == "ok"


def test_exception_releases_lock_and_preserves_inode(stores):
    audit, _ = stores
    before = audit.lock_path.stat()
    with pytest.raises(RuntimeError):
        with audit.transaction():
            raise RuntimeError("Test exception")
    fd = os.open(audit.lock_path, os.O_RDWR)
    try:
        checkpoint.fcntl.flock(fd, checkpoint.fcntl.LOCK_EX | checkpoint.fcntl.LOCK_NB)
    finally:
        os.close(fd)
    audit.record("next", {})
    after = audit.lock_path.stat()
    assert after.st_ino == before.st_ino
    assert after.st_mode & 0o777 == 0o600


@pytest.mark.parametrize("unavailable", [False, True])
def test_lock_failure_blocks_checkpoint_operations(stores, tmp_path, monkeypatch, unavailable):
    audit, _ = stores
    before = audit.checkpoint.read_bytes()

    def fail(*args):
        raise OSError("Lock unsupported")

    if unavailable:
        monkeypatch.setattr(checkpoint, "fcntl", None)
    else:
        monkeypatch.setattr(checkpoint.fcntl, "flock", fail)
    destination = tmp_path / "blocked.db"
    for operation in (audit.verify, audit.enroll, lambda: audit.record("blocked", {}),
                      lambda: audit.copy_verified(destination)):
        with pytest.raises(AuditError, match="locking"):
            operation()
    assert audit.checkpoint.read_bytes() == before
    assert ApprovalAudit(audit.path).verify() == 1
    assert not destination.exists()


def test_symlink_and_relative_path_use_same_lock(stores, tmp_path, monkeypatch):
    audit, copy = stores
    alias = tmp_path / "alias.json"
    alias.symlink_to(audit.checkpoint)
    monkeypatch.chdir(tmp_path)
    other = CheckpointAudit(copy, alias.relative_to(tmp_path))
    assert other.lock_path == audit.lock_path
    other.record("next", {})
    assert alias.is_symlink()
    assert other.verify() == 2
    with pytest.raises(AuditError, match="mismatch"):
        audit.verify()
