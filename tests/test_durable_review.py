import errno
import json
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from app.security.audit import ApprovalAudit, AuditError
from app.security.checkpoint import CheckpointAudit
from app.security.reviewer_auth import peer_uid
from app.review_service import exchange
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
    a, b = socket.socketpair()
    with a, b:
        if os.getuid() == 0:
            with pytest.raises(PermissionError):
                peer_uid(a)
        else:
            try:
                assert peer_uid(a) == os.getuid()
            except PermissionError as error:
                if error.errno != 1:
                    raise
                pytest.skip("Sandbox blocks SO_PEERCRED")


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


def test_real_unix_service_restart(tmp_path):
    import time
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from app.review_client import call

    if os.getuid() == 0:
        pytest.skip("Service refuses root")
    uid = os.getuid()
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    (state / "access.json").write_text(json.dumps({"reviewers": [uid], "submitters": [uid]}))
    (state / "scope.json").write_text('{"allowed_assets":["local"]}')
    command = [sys.executable, "-m", "app.review_service", "--state", str(state)]
    subprocess.run(command + ["--initialize"], check=True, timeout=10)
    with TemporaryDirectory(prefix="myagent-") as directory:
        path = Path(directory) / "review.sock"
        probe_path = Path(directory) / "probe.sock"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.bind(str(probe_path))
        except PermissionError as error:
            if error.errno != errno.EPERM:
                raise
            pytest.skip("Host blocks Unix socket creation or bind (EPERM)")
        probe_path.unlink()

        def start():
            process = subprocess.Popen(command + ["--socket", str(path)])
            for _ in range(100):
                if path.is_socket() and path.stat().st_mode & 0o777 == 0o660:
                    return process
                if process.poll() is not None:
                    break
                time.sleep(0.03)
            process.kill()
            process.wait(timeout=10)
            pytest.fail("Unix listener did not start")

        server = start()
        try:
            pending = call(str(path), {"action": "submit", "asset_id": "local",
                                      "observation": "sample", "reviewer_uid": uid})
        finally:
            server.kill()
            server.wait(timeout=10)
        path.unlink()
        server = start()
        try:
            op = pending["operation_id"]
            preview = call(str(path), {"action": "preview", "operation_id": op})
            assert call(str(path), {"action": "decide", "operation_id": op,
                                    "binding": preview["binding"], "accepted": True}) == {"status": "approved"}
            assert call(str(path), {"action": "draft", "operation_id": op})["status"] == "drafted"
        finally:
            server.kill()
            server.wait(timeout=10)
