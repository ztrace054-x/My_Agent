import errno
import json
import os
import socket
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from app.review_service import exchange
from app.security.audit import ApprovalAudit, AuditError
from app.security.checkpoint import CheckpointAudit
from app.security.reviewer_auth import peer_uid
from app.workflows.durable_review import DurableReview, ReviewDenied


@pytest.fixture
def review(tmp_path):
    db = tmp_path / "ledger.sqlite3"
    ApprovalAudit(db).verify()
    audit = CheckpointAudit(db, tmp_path / "checkpoint.json")
    audit.enroll()
    (tmp_path / "scope.json").write_text('{"allowed_assets":["local"]}')
    (tmp_path / "access.json").write_text('{"reviewers":[22],"submitters":[11]}')
    return DurableReview(audit, tmp_path)


def submit(review):
    return review.handle(11, {"action": "submit", "reviewer_uid": 22, "asset_id": "local",
                              "observation": "password=synthetic-value"})["operation_id"]


def decision(review, operation):
    preview = review.handle(22, {"action": "preview", "operation_id": operation})
    assert "synthetic-value" not in preview["observation"]
    return {"action": "decide", "operation_id": operation,
            "binding": preview["binding"], "accepted": True}


def test_restart_and_replay(review):
    operation = submit(review)
    command = decision(review, operation)
    script = """import os,sys,json
from pathlib import Path
from app.security.checkpoint import CheckpointAudit
from app.workflows.durable_review import DurableReview, ReviewDenied
p=Path(sys.argv[1])
r=DurableReview(CheckpointAudit(p/'ledger.sqlite3',p/'checkpoint.json'),p)
assert r.handle(22,json.loads(sys.argv[2]))['status']=='approved'
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", script, str(review.directory), json.dumps(command)],
                   check=True, timeout=10)
    with pytest.raises(ReviewDenied):
        review.handle(22, command)
    assert review.handle(22, {"action": "draft", "operation_id": operation})["status"] == "drafted"
    assert review.audit.verify() == 2


@pytest.mark.parametrize("failure", ["uid", "revoked", "expired", "binding", "evidence", "policy", "anchor"])
def test_rejects_invalid_decisions(review, failure):
    op = submit(review)
    command = decision(review, op)
    uid = 22
    if failure == "uid":
        uid = 11
    elif failure == "revoked":
        (review.directory / "access.json").write_text('{"reviewers":[],"submitters":[11]}')
    elif failure == "expired":
        now = review.clock()
        review.clock = lambda: now + timedelta(hours=1)
    elif failure == "binding":
        command["binding"] = "incorrect"
    elif failure == "evidence":
        (review.directory / (op + ".json")).write_text('"changed"')
    elif failure == "policy":
        (review.directory / "scope.json").write_text('{"allowed_assets":["local","other"]}')
    else:
        review.audit.checkpoint.write_text("{}")
    with pytest.raises((ReviewDenied, AuditError)):
        review.handle(uid, command)
    assert ApprovalAudit(review.audit.path).verify() == 1


def test_concurrent_approval_and_rejection(review):
    op = submit(review)
    command = decision(review, op)

    def decide(accepted):
        try:
            return review.handle(22, {**command, "accepted": accepted})["status"]
        except ReviewDenied:
            return "blocked"

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(decide, [True, False]))
    assert results.count("blocked") == 1
    assert review.audit.verify() == 2
    if "declined" in results:
        with pytest.raises(ReviewDenied):
            review.handle(22, {"action": "draft", "operation_id": op})


def test_kernel_identity():
    from types import SimpleNamespace
    with pytest.raises(PermissionError):
        peer_uid(SimpleNamespace(family=socket.AF_INET))
    if os.geteuid() == 0:
        pytest.skip("K1 requires a non-root service identity")
    try:
        a, b = socket.socketpair()
        with a, b:
            raw = a.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII"))
            pid, uid, gid = struct.unpack("iII", raw)
            assert (pid, uid, gid) == (os.getpid(), os.geteuid(), os.getegid())
            assert peer_uid(a) == uid
    except PermissionError as error:
        if error.errno == errno.EPERM:
            pytest.skip("Sandbox blocks SO_PEERCRED")
        raise


def test_protocol_rejects_duplicate_keys(monkeypatch):
    monkeypatch.setattr("app.review_service.peer_uid", lambda connection: 22)
    from unittest.mock import Mock

    connection = Mock()
    connection.recv.return_value = b'{"action":"preview","action":"decide"}\n'
    exchange(connection, None)
    assert json.loads(connection.sendall.call_args.args[0]) == {"status": "blocked"}


def test_corrupt_ledger_blocks_draft(review):
    op = submit(review)
    review.handle(22, decision(review, op))
    review.audit.path.write_bytes(b"corrupt")
    with pytest.raises(AuditError):
        review.handle(22, {"action": "draft", "operation_id": op})


def test_real_unix_listener_restart():
    import time
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from app.review_client import call

    if os.getuid() == 0:
        pytest.skip("Service refuses root")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM):
            pass
    except PermissionError as error:
        if error.errno != errno.EPERM:
            raise
        pytest.skip("Host blocks Unix listener creation (EPERM)")

    uid, gid = os.geteuid(), os.getegid()
    with TemporaryDirectory(prefix="ma-", dir=Path.home()) as directory:
        parent = Path(directory)
        state = parent / "state"
        state.mkdir(mode=0o700)
        endpoint = parent / "socket"
        endpoint.mkdir()
        endpoint.chmod(0o2750)
        path = endpoint / "review.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(str(endpoint / "probe"))
            except PermissionError as error:
                if error.errno != errno.EPERM:
                    raise
                pytest.skip("Host blocks Unix bind (EPERM)")
        (endpoint / "probe").unlink()
        reviewers, submitters = [uid + 1], [uid + 2]
        (state / "access.json").write_text(json.dumps({"reviewers": reviewers, "submitters": submitters}))
        command = [sys.executable, "-m", "app.review_service", "--state", str(state)]
        subprocess.run(command + ["--initialize"], check=True, timeout=10)
        command += ["--socket", str(path), "--socket-gid", str(gid)]
        for _ in range(2):
            server = subprocess.Popen(command)
            try:
                for _ in range(100):
                    if path.is_socket() and path.stat().st_mode & 0o777 == 0o660:
                        break
                    if server.poll() is not None:
                        pytest.fail("Unix listener exited at startup")
                    time.sleep(0.03)
                else:
                    pytest.fail("Unix listener did not start")
                assert call(str(path), {"action": "preview", "operation_id": "a" * 32},
                            service_uid=uid) == {"status": "blocked"}
            finally:
                server.terminate()
                assert server.wait(timeout=10) == 0
            assert not path.exists()
        events = (state / "security-events.jsonl").read_text().splitlines()
        assert [json.loads(record)["uid"] for record in events] == [uid, uid]


@pytest.mark.parametrize("config", [
    {"reviewers": [11, 22], "submitters": [11]},
    {"reviewers": [22], "submitters": [os.geteuid()]},
    {"reviewers": [True], "submitters": [11]},
    {"reviewers": [2**32 - 1], "submitters": [11]},
])
def test_role_config_fails_closed(review, config):
    (review.directory / "access.json").write_text(json.dumps(config))
    with pytest.raises(ValueError):
        review.config()


@pytest.mark.parametrize("uid,reviewer", [(11, 11), (99, 22), (22, 22)])
def test_role_denial_leaves_no_request(review, uid, reviewer):
    with pytest.raises(ReviewDenied):
        review.handle(uid, {"action": "submit", "reviewer_uid": reviewer,
                            "asset_id": "local", "observation": "example"})
    assert review.audit.verify() == 0


def test_wrong_role_is_denied_before_transaction(review, monkeypatch):
    def unexpected_transaction():
        pytest.fail("Wrong role must not open the ledger")

    monkeypatch.setattr(review.audit, "transaction", unexpected_transaction)
    with pytest.raises(ReviewDenied):
        review.handle(11, {"action": "draft", "operation_id": "a" * 32})


def test_request_attribution_and_pending_quota(review, monkeypatch):
    monkeypatch.setattr("app.workflows.durable_review.PENDING_LIMIT", 1)
    operation = submit(review)
    with review.audit.transaction() as connection:
        pending = review.event(connection, "v6:request:" + operation)
        assert pending["submitter_uid"] == 11
        assert pending["reviewer_uid"] == 22
    with pytest.raises(ReviewDenied, match="Pending quota"):
        submit(review)
    review.handle(22, decision(review, operation))
    assert submit(review) != operation


def test_evidence_retention_quota(review, monkeypatch):
    monkeypatch.setattr("app.workflows.durable_review.EVIDENCE_LIMIT", 1)
    submit(review)
    with pytest.raises(ReviewDenied, match="Evidence quota"):
        submit(review)
    assert review.audit.verify() == 1


def test_other_allowlisted_reviewer_has_no_access(review):
    operation = submit(review)
    (review.directory / "access.json").write_text('{"reviewers":[22,33],"submitters":[11]}')
    with pytest.raises(ReviewDenied):
        review.handle(33, {"action": "preview", "operation_id": operation})


def test_protocol_metadata_log(review, monkeypatch):
    from unittest.mock import Mock

    from app.security.review_events import ReviewEvents

    events = ReviewEvents(review.directory)
    connection = Mock()
    operation = submit(review)
    command = decision(review, operation)
    uid = 22
    monkeypatch.setattr("app.review_service.peer_uid", lambda channel: uid)
    connection.recv.return_value = json.dumps({**command, "binding": "private-synthetic"}).encode() + b"\n"
    exchange(connection, review, events)
    assert review.audit.verify() == 1
    connection.recv.return_value = json.dumps(command).encode() + b"\n"
    exchange(connection, review, events)
    connection.recv.return_value = json.dumps({"action": "draft", "operation_id": operation}).encode() + b"\n"
    exchange(connection, review, events)
    now = review.clock()
    review.clock = lambda: now + timedelta(hours=1)
    exchange(connection, review, events)
    content = events.path.read_text()
    records = [json.loads(line) for line in content.splitlines()]
    assert [record["outcome"] for record in records] == ["denied", "approved", "drafted", "expired"]
    assert all(record["uid"] == 22 and record["timestamp"] for record in records)
    assert records[0]["operation_id"] is None
    assert records[-1]["operation_id"] == operation
    assert "private-synthetic" not in content
    assert events.path.stat().st_mode & 0o777 == 0o600


def test_submit_receipt_retry_is_bound_to_actor_content_and_policy(review):
    request = {"action": "submit", "asset_id": "local", "reviewer_uid": 22,
               "observation": "fixture", "request_id": "c" * 32}
    with ThreadPoolExecutor(max_workers=2) as executor:
        receipts = list(executor.map(lambda _: review.handle(11, request), range(2)))
    assert receipts[0] == receipts[1]
    assert review.audit.verify() == 1
    with pytest.raises(ReviewDenied):
        review.handle(11, {**request, "observation": "different"})
    with pytest.raises(ValueError):
        review.handle(11, {**request, "request_id": ""})
    assert review.audit.verify() == 1


def test_interrupted_submit_can_reuse_last_evidence_slot(review, monkeypatch):
    from app.workflows import durable_review

    monkeypatch.setattr(durable_review, "EVIDENCE_LIMIT", 1)
    request = {"action": "submit", "reviewer_uid": 22, "asset_id": "local",
               "observation": "sample", "request_id": "1" * 32}
    with monkeypatch.context() as cut:
        def interrupt(*args):
            raise OSError("interrupted before recording request")
        cut.setattr(review.audit, "append_checked", interrupt)
        with pytest.raises(AuditError):
            review.handle(11, request)
    assert review.audit.verify() == 0
    with pytest.raises((ReviewDenied, AuditError)):
        review.handle(11, {**request, "observation": "different"})
    response = review.handle(11, request)
    assert response == review.handle(11, request)
    assert review.audit.verify() == 1
    with pytest.raises(ReviewDenied, match="Evidence quota"):
        review.handle(11, {**request, "request_id": "2" * 32})


def test_r6_peer_denial_reaches_evidence_helper(review):
    from app.security.audit import canonical
    from app.security.review_events import ReviewEvents

    # exchange receives the already authenticated peer UID from serve_peer.
    alternate = 33
    operation = submit(review)
    (review.directory / "access.json").write_text(canonical(
        {"reviewers": [22, alternate], "submitters": [11]}
    ))
    events = ReviewEvents(review.directory)
    client, server = socket.socketpair()
    with client, server:
        client.sendall(canonical({"action": "preview", "operation_id": operation}).encode() + b"\n")
        exchange(server, review, events, uid=alternate)
        assert json.loads(client.recv(1024)) == {"status": "blocked"}
    expected = [[alternate, "preview", operation, "denied"]]
    subprocess.run(
        [sys.executable, "-B", "-m", "verification.acceptance", "--helper", "identity_evidence",
         "--state", str(review.directory), "--service-uid", str(os.geteuid())],
        input=canonical(expected), text=True, capture_output=True, check=True,
    )
    assert review.audit.verify() == 1
