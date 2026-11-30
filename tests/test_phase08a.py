import errno
import json
import os
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest

from app.review_service import LIMIT, exchange, read_frame, trusted_directory
from app.security.redaction import redact_evidence
from app.security.review_events import ReviewEvents
from verification.isolation import expect_denied, fixture


def test_real_kernel_uid_in_local_security_log(tmp_path):
    uid = os.geteuid()
    if uid == 0:
        pytest.skip("Kernel UID validation rejects root")
    try:
        client, server = socket.socketpair()
    except PermissionError as error:
        if error.errno != errno.EPERM:
            raise
        pytest.skip("Host blocks socket pairs (EPERM)")
    events = ReviewEvents(tmp_path)
    with client, server:
        client.sendall(b'{}\n')
        review = Mock()
        review.handle.side_effect = ValueError("Malformed request")
        exchange(server, review, events)
        assert client.recv(1024) == b'{"status":"blocked"}\n'
    review.handle.assert_called_once_with(uid, {})
    record = json.loads(events.path.read_text())
    assert record["uid"] == uid
    assert record["outcome"] == "invalid_request"


@pytest.mark.parametrize("frame", [b"", b"{}\n\n" + b" " * LIMIT, b"{}"])
def test_frame_rejects_incomplete_or_oversized(frame):
    connection = Mock()
    from io import BytesIO
    connection.recv.side_effect = BytesIO(frame).read
    with pytest.raises(ValueError):
        read_frame(connection)


def test_frame_timeout_propagates():
    connection = Mock()
    connection.recv.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        read_frame(connection)


def test_protected_directory_rejects_unexpected_mode_owner_group_or_symlink():
    with TemporaryDirectory(prefix="ma-", dir=Path.home()) as name:
        home = Path(name)
        endpoint = home / "endpoint"
        endpoint.mkdir(mode=0o750)
        endpoint.chmod(0o2750)
        with trusted_directory(endpoint, mode=0o2750, gid=os.getegid()) as fd:
            assert os.path.samestat(os.fstat(fd), endpoint.stat())
        with pytest.raises(PermissionError), trusted_directory(endpoint, mode=0o2750, gid=os.getegid() + 1):
            pytest.fail("Accepted unexpected group")
        with pytest.raises(PermissionError), trusted_directory(endpoint, mode=0o700):
            pytest.fail("Accepted unexpected mode")
        alias = home / "alias"
        alias.symlink_to(endpoint, target_is_directory=True)
        with pytest.raises(OSError), trusted_directory(alias, mode=0o2750):
            pytest.fail("Accepted linked directory")
        home.chmod(0o720)
        with pytest.raises(PermissionError), trusted_directory(endpoint, mode=0o2750):
            pytest.fail("Accepted writable ancestor")


def test_denial_is_not_missing_path(tmp_path):
    def denied():
        raise PermissionError(errno.EACCES, "Denied")
    assert expect_denied(denied) == "EACCES"
    with pytest.raises(FileNotFoundError):
        expect_denied(lambda: os.open(tmp_path / "missing", os.O_RDONLY))


def test_fixture_rejects_overlapping_roles(tmp_path):
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({
        "socket_gid": 22,
        "roles": {role: {"uid": 11, "gid": 22, "groups": [22]}
                  for role in ("service", "reviewer", "submitter", "outsider")},
    }))
    with pytest.raises(ValueError, match="distinct"):
        fixture(path)


@pytest.mark.parametrize("text", [
    "token=synthetic", "secret=synthetic", "pwd=synthetic",
    "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----",
    "eyJsynthetic.eyJfixture.synthetic",
])
def test_masks_common_credential_formats(text):
    assert "synthetic" not in redact_evidence(text)


def test_log_rotation_bounds_use(tmp_path):
    events = ReviewEvents(tmp_path)
    events.limit = 200
    for _ in range(10):
        events.write(12, "preview", None, "denied")
    assert events.path.stat().st_size <= events.limit
    assert events.previous.stat().st_size <= events.limit
    assert len(list(tmp_path.iterdir())) == 2


def test_bounded_admission_keeps_another_uid_available(monkeypatch):
    from threading import Event
    from unittest.mock import MagicMock

    from app.review_service import serve

    idle = [MagicMock(uid=11), MagicMock(uid=11)]
    overflow, reviewer = MagicMock(uid=11), MagicMock(uid=22)
    reviewer_finished, release_idle = Event(), Event()
    connections = iter([*idle, overflow, reviewer])

    def accept():
        try:
            return next(connections), None
        except StopIteration:
            assert reviewer_finished.wait(2), "Another UID could not proceed"
            release_idle.set()
            raise TimeoutError

    def process(connection, review, events, uid):
        if uid == 11:
            assert release_idle.wait(2)
        else:
            reviewer_finished.set()

    listener = Mock()
    listener.accept.side_effect = accept
    events = Mock()
    monkeypatch.setattr("app.review_service.peer_uid", lambda connection: connection.uid)
    monkeypatch.setattr("app.review_service.exchange", process)
    serve(listener, Mock(), events, release_idle.is_set)
    events.write.assert_called_once_with(11, None, None, "connection_limit")


@pytest.mark.parametrize("after_checkpoint", [False, True])
def test_abrupt_exit_boundary_preserves_fail_closed_state(tmp_path, after_checkpoint):
    import subprocess
    import sys

    from app.security.audit import ApprovalAudit
    from app.security.checkpoint import CheckpointAudit

    db, pin = tmp_path / "ledger.sqlite3", tmp_path / "checkpoint.json"
    ApprovalAudit(db).record("original", {"kind": "fixture"})
    audit = CheckpointAudit(db, pin)
    assert audit.enroll() == 1
    script = """
import os, sys
from pathlib import Path
from app.security.checkpoint import CheckpointAudit
audit = CheckpointAudit(Path(sys.argv[1]), Path(sys.argv[2]))
with audit.transaction() as connection:
    head = audit.checked_head(connection)
    if sys.argv[3] == "True":
        audit.append_checked(connection, head, "interrupted", {"kind": "fixture"})
    else:
        audit.append(connection, *head, "interrupted", {"kind": "fixture"})
    os._exit(70)
"""
    result = subprocess.run([sys.executable, "-c", script, str(db), str(pin),
                             str(after_checkpoint)], check=False, timeout=10)
    assert result.returncode == 70
    assert ApprovalAudit(db).verify() == 1
    expected = 2 if after_checkpoint else 1
    assert audit.verify() == expected
    assert audit.verify() == expected
    assert not audit.intent.exists()


def test_denied_request_does_not_log_unvalidated_operation(tmp_path):
    from app.workflows.durable_review import ReviewDenied

    connection = Mock()
    connection.recv.return_value = b'{"action":"preview","operation_id":"sensitive text"}\n'
    review = Mock()
    review.handle.side_effect = ReviewDenied("Unauthorized peer")
    events = ReviewEvents(tmp_path)
    exchange(connection, review, events, uid=123)
    record = json.loads(events.path.read_bytes())
    assert (record["action"], record["operation_id"], record["outcome"]) == ("preview", None, "denied")
    assert "sensitive text" not in events.path.read_text()
    connection.sendall.assert_called_once_with(b'{"status":"blocked"}\n')
