"""Local authenticated review service. Run as a dedicated non-root account."""
import argparse
import json
import os
import socket
import stat
from pathlib import Path
from time import monotonic

from app.core.config import reject_constant, unique_object
from app.security.audit import ApprovalAudit, AuditError, canonical
from app.security.checkpoint import CheckpointAudit
from app.security.reviewer_auth import peer_uid
from app.workflows.durable_review import DurableReview, ReviewDenied

LIMIT = 128 * 1024


def read_frame(connection):
    deadline = monotonic() + 3
    frame = bytearray()
    while len(frame) <= LIMIT:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Request deadline exceeded")
        connection.settimeout(remaining)
        chunk = connection.recv(min(8192, LIMIT + 1 - len(frame)))
        if not chunk:
            break
        frame.extend(chunk)
        if b"\n" in chunk:
            break
    if len(frame) > LIMIT or not frame.endswith(b"\n"):
        raise ValueError("Invalid frame")
    return frame


def exchange(connection, review):
    connection.settimeout(3)
    try:
        uid = peer_uid(connection)
        frame = read_frame(connection)
        request = json.loads(frame.decode("utf-8"), object_pairs_hook=unique_object,
                             parse_constant=reject_constant)
        if not isinstance(request, dict):
            raise ValueError("Expected request object")
        response = review.handle(uid, request)
    except (ReviewDenied, AuditError, OSError, ValueError, TypeError, KeyError, RecursionError, AttributeError):
        response = {"status": "blocked"}
    try:
        connection.settimeout(3)
        connection.sendall(canonical(response).encode() + b"\n")
    except OSError:
        pass


def directory(path, *, private):
    info = path.stat()
    disallowed = 0o077 if private else 0o022
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & disallowed:
        raise PermissionError("Unsafe service directory")
    return path.resolve(strict=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--initialize", action="store_true")
    args = parser.parse_args()
    if not hasattr(socket, "SO_PEERCRED") or os.geteuid() == 0:
        parser.error("A non-root Linux service account is required")
    os.umask(0o077)
    state = directory(args.state, private=True)
    database, anchor = state / "ledger.sqlite3", state / "checkpoint.json"
    audit = CheckpointAudit(database, anchor)
    if args.initialize:
        # Reserve a new installation independently of SQLite's open-or-create.
        if any(os.path.lexists(path) for path in (database, anchor, audit.lock_path)):
            parser.error("Audit state already exists")
        with (state / "initialized").open("x"):
            pass
        ApprovalAudit(database).verify()
        audit.enroll()
        return
    if args.socket is None:
        parser.error("--socket is required")
    sock_path = directory(args.socket.parent, private=False) / args.socket.name
    audit.verify()
    review = DurableReview(audit, state)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(sock_path))
        try:
            sock_path.chmod(0o660)
            listener.listen(16)
            while True:
                connection, _ = listener.accept()
                with connection:
                    exchange(connection, review)
        finally:
            sock_path.unlink()


if __name__ == "__main__":
    main()
