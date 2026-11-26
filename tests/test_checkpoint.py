import sqlite3

import pytest

from app import __main__ as cli
from app.security.audit import ApprovalAudit, AuditError
from app.security.checkpoint import CheckpointAudit


@pytest.fixture
def pinned(tmp_path):
    db = tmp_path / "audit.sqlite3"
    ApprovalAudit(db).record("first", {"accepted": False})
    audit = CheckpointAudit(db, tmp_path / "anchor.json")
    assert audit.enroll() == 1
    return audit


def test_backup_and_cli_recovery(pinned, tmp_path, monkeypatch, capsys):
    backup = tmp_path / "backup.sqlite3"
    restored = tmp_path / "restored.sqlite3"
    assert pinned.copy_verified(backup) == 1
    pinned.path.write_bytes(b"corrupt")
    original = pinned.path.read_bytes()
    monkeypatch.setattr("sys.argv", [
        "app", "--audit-db", str(backup), "--checkpoint", str(pinned.checkpoint),
        "--recover-audit", str(restored),
    ])
    assert cli.main() == 0
    assert '"status": "recovered"' in capsys.readouterr().out
    assert CheckpointAudit(restored, pinned.checkpoint).verify() == 1
    assert pinned.path.read_bytes() == original


def test_valid_older_history_rejected(pinned, tmp_path):
    older = tmp_path / "older.sqlite3"
    pinned.copy_verified(older)
    pinned.record("second", {"accepted": True})
    assert ApprovalAudit(older).verify() == 1
    with pytest.raises(AuditError):
        CheckpointAudit(older, pinned.checkpoint).copy_verified(tmp_path / "blocked.db")
    assert not (tmp_path / "blocked.db").exists()


@pytest.mark.parametrize("change", ["missing", "malformed", "sqlite"])
def test_corruption_blocks_writes(pinned, change):
    if change == "missing":
        pinned.checkpoint.unlink()
    elif change == "malformed":
        pinned.checkpoint.write_bytes(b"{}")
    else:
        with sqlite3.connect(pinned.path) as connection:
            connection.execute("DELETE FROM events")
    with pytest.raises(AuditError):
        pinned.record("fail", {"accepted": True})


def test_existing_outputs_preserved(pinned, tmp_path):
    existing = tmp_path / "existing.db"
    existing.write_bytes(b"keep")
    with pytest.raises(AuditError):
        pinned.copy_verified(existing)
    with pytest.raises(AuditError):
        pinned.enroll()
    assert existing.read_bytes() == b"keep"
    assert pinned.verify() == 1


def test_sqlite_failure_preserves_checkpoint(pinned):
    head = pinned.checkpoint.read_bytes()
    with pytest.raises(AuditError):
        pinned.record("first", {})
    assert pinned.checkpoint.read_bytes() == head
    assert pinned.verify() == 1


@pytest.mark.parametrize("after_publish", [False, True])
def test_interrupted_checkpoint_update(pinned, monkeypatch, after_publish):
    from app.security import checkpoint
    publish = checkpoint.publish

    def interrupted(*args, **kwargs):
        if after_publish:
            publish(*args, **kwargs)
        raise OSError("simulated interruption")

    monkeypatch.setattr(checkpoint, "publish", interrupted)
    with pytest.raises(AuditError):
        pinned.record("second", {})
    assert ApprovalAudit(pinned.path).verify() == 1
    monkeypatch.undo()
    assert pinned.verify() == 1  # Only the intent could have been published.
    assert not pinned.intent.exists()


def test_different_valid_history_with_same_count_rejected(pinned, tmp_path):
    replacement = tmp_path / "replacement.sqlite3"
    ApprovalAudit(replacement).record("different", {"accepted": True})
    assert ApprovalAudit(replacement).verify() == 1
    with pytest.raises(AuditError, match="checkpoint mismatch"):
        CheckpointAudit(replacement, pinned.checkpoint).verify()


@pytest.mark.parametrize("damage", ["other_database", "missing_pin", "bad_payload", "wrong_pin"])
def test_pending_recovery_requires_matching_proof(pinned, tmp_path, monkeypatch, damage):
    import json

    from app.security import checkpoint
    other = tmp_path / "other.db"
    pinned.copy_verified(other)
    original = checkpoint.publish

    def stop_after_pin(path, *args, **kwargs):
        original(path, *args, **kwargs)
        if path == pinned.checkpoint:
            raise OSError("interrupted")

    monkeypatch.setattr(checkpoint, "publish", stop_after_pin)
    with pytest.raises(AuditError):
        pinned.record("second", {})
    monkeypatch.undo()
    target = pinned
    if damage == "other_database":
        target = CheckpointAudit(other, pinned.checkpoint)
    elif damage == "missing_pin":
        pinned.checkpoint.unlink()
    elif damage == "bad_payload":
        intent = json.loads(pinned.intent.read_bytes())
        intent["payload"] += " "
        pinned.intent.write_text(json.dumps(intent))
    else:
        pinned.checkpoint.write_bytes(b"{}")
    with pytest.raises(AuditError):
        target.verify()
    assert pinned.intent.exists()
    assert ApprovalAudit(target.path).verify() == 1


def test_restart_after_sqlite_commit_before_intent_retirement(pinned, monkeypatch):
    from pathlib import Path
    unlink = Path.unlink

    def stop_at_cleanup(path, *args, **kwargs):
        if path == pinned.intent:
            raise OSError("interrupted after commit")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", stop_at_cleanup)
    with pytest.raises(AuditError):
        pinned.record("second", {})
    assert ApprovalAudit(pinned.path).verify() == 2
    assert pinned.intent.exists()
    monkeypatch.undo()
    restarted = CheckpointAudit(pinned.path, pinned.checkpoint)
    assert restarted.verify() == 2
    assert restarted.verify() == 2
    assert not restarted.intent.exists()
