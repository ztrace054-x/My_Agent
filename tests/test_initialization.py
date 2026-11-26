import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.security import initialization as init
from app.security.audit import AuditError
from app.security.checkpoint import CheckpointAudit


@pytest.mark.parametrize("boundary", range(1, 8))
def test_process_death_and_retry(tmp_path, boundary):
    # Terminate after each completed file or directory fsync in the first run.
    script = """
import os, sys
from pathlib import Path
from app.security.initialization import initialize
count = 0
original = os.fsync
def stop(fd):
    global count
    original(fd)
    count += 1
    if count == int(sys.argv[2]):
        os._exit(70)
os.fsync = stop
initialize(Path(sys.argv[1]))
"""
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path), str(boundary)], check=False)
    assert result.returncode == 70
    init.initialize(tmp_path)
    init.require_ready(tmp_path)
    audit = CheckpointAudit(tmp_path / init.DATABASE, tmp_path / init.PIN)
    audit.record("example", {"ok": True})
    init.initialize(tmp_path)
    assert audit.verify() == 1


def put(path: Path, data: bytes):
    path.write_bytes(data)
    path.chmod(0o600)


@pytest.mark.parametrize("name,data", [
    (init.PIN, b"mismatch"), (init.DATABASE, b"bad db"),
    (init.DATABASE + ".genesis", b"bad prefix"),
    ("ledger.sqlite3-wal", b"unfinished"), ("security-events.jsonl", b"evidence"),
])
def test_conflicts_preserved(tmp_path, name, data):
    put(tmp_path / init.INTENT, b"")
    put(tmp_path / name, data)
    with pytest.raises(AuditError):
        init.initialize(tmp_path)
    assert (tmp_path / name).read_bytes() == data
    assert not (tmp_path / init.READY).exists()


def test_partial_stage_and_legacy_marker(tmp_path):
    put(tmp_path / init.READY, b"")
    with pytest.raises((AuditError, FileNotFoundError)):
        init.initialize(tmp_path)
    (tmp_path / init.READY).rename(tmp_path / init.INTENT)
    put(tmp_path / (init.DATABASE + ".genesis"), init.genesis()[:29])
    init.initialize(tmp_path)
    init.require_ready(tmp_path)


def test_symlink_conflict(tmp_path):
    put(tmp_path / init.INTENT, b"")
    (tmp_path / init.DATABASE).symlink_to(tmp_path / init.INTENT)
    with pytest.raises(AuditError):
        init.initialize(tmp_path)


def test_restart_recovers_before_socket_setup():
    from argparse import Namespace
    from tempfile import TemporaryDirectory

    from app.review_service import run

    with TemporaryDirectory(dir=Path.home()) as directory:
        state = Path(directory)
        put(state / init.INTENT, b"")
        put(state / "access.json", b'{"reviewers":[],"submitters":[]}')
        # Stop at the missing endpoint parent, after real startup verified the ledger.
        args = Namespace(initialize=False, state=state, socket=state/"absent"/"socket", socket_gid=1)
        mask = os.umask(0o077)
        try:
            with pytest.raises(FileNotFoundError):
                run(args)
        finally:
            os.umask(mask)
        init.require_ready(state)
        assert CheckpointAudit(state / init.DATABASE, state / init.PIN).verify() == 0


def test_populated_legacy_state_retains_ledger_and_pin(tmp_path):
    from app.security.audit import ApprovalAudit

    database = tmp_path / init.DATABASE
    ApprovalAudit(database).record("legacy-operation", {"ok": True})
    audit = CheckpointAudit(database, tmp_path / init.PIN)
    audit.enroll()
    put(tmp_path / init.READY, b"")
    before = [p.read_bytes() for p in (database, audit.checkpoint)]
    init.initialize(tmp_path)
    assert [p.read_bytes() for p in (database, audit.checkpoint)] == before
    assert audit.verify() == 1
