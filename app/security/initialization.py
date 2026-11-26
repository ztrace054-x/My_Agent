"""Crash-safe publication of a fresh genesis ledger under the service lock."""
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from app.security.audit import GENESIS, ApprovalAudit, AuditError, create_schema
from app.security.checkpoint import CheckpointAudit

INTENT = ".genesis-v1"
READY = "initialized"
DATABASE = "ledger.sqlite3"
PIN = "checkpoint.json"
CONFIG = {"access.json", "scope.json", "service.lock"}


def sync_directory(state: Path) -> None:
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise AuditError("Unsafe initialization evidence")


def genesis() -> bytes:
    with closing(sqlite3.connect(":memory:")) as connection:
        create_schema(connection)
        if ApprovalAudit.validate(connection) != (0, GENESIS):
            raise AuditError("Invalid genesis image")
        return connection.serialize()


def contents(path: Path, maximum: int) -> bytes:
    private(path)
    with path.open("rb") as stream:
        return stream.read(maximum + 1)


def initialize(state: Path) -> None:
    """Caller holds service.lock in a private directory with trusted ancestry."""
    names = {p.name for p in state.iterdir()} - CONFIG
    intent, ready = state / INTENT, state / READY
    if READY in names:
        require_ready(state)
        CheckpointAudit(state / DATABASE, state / PIN).verify()
        sync_directory(state)
        return
    if not names:
        fd = os.open(intent, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    elif INTENT not in names:
        raise AuditError("Existing state has no genesis intent")
    if contents(intent, 0):
        raise AuditError("Invalid genesis intent")
    sync_directory(state)
    files = [(DATABASE, genesis()), (PIN, CheckpointAudit.encoded((0, GENESIS)))]
    published = {INTENT}
    reachable = [published.copy()]
    for name, _ in files:
        reachable.append(published | {name + ".genesis"})
        published.add(name)
        reachable.append(published.copy())
    if (names or {INTENT}) not in reachable:
        raise AuditError("Unexpected partial initialization state")
    for name, expected in files:
        stage = state / (name + ".genesis")
        target = state / name
        if name in names:
            if contents(target, len(expected)) != expected:
                raise AuditError("Conflicting published genesis evidence")
            continue
        if stage.name in names:
            prefix = contents(stage, len(expected))
            if not expected.startswith(prefix):
                raise AuditError("Conflicting staged genesis evidence")
        else:
            prefix = b""
        mode = "ab" if stage.name in names else "xb"
        with stage.open(mode) as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(expected[len(prefix):])
            stream.flush()
            os.fsync(stream.fileno())
        stage.rename(target)
        sync_directory(state)
    intent.rename(ready)
    sync_directory(state)


def require_ready(state: Path) -> None:
    pending = (INTENT, DATABASE + ".genesis", PIN + ".genesis")
    if any(os.path.lexists(state / name) for name in pending) or contents(state / READY, 0):
        raise AuditError("Initialization incomplete")
    for name in (DATABASE, PIN):
        private(state / name)
