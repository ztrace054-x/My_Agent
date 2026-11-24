"""Verify kernel-peer identity observations recorded by the review service."""

import json
import os
import stat
from pathlib import Path

MAX_LOG_BYTES = 512 * 1024


def verify_peer_identity_events(path: Path, expected) -> int:
    """Require exact (uid, action, operation_id, outcome) tuples in the service log.

    The caller must run as the dedicated service account. The log is opened without
    following symlinks and its ownership, mode, link count and size are checked.
    """
    required = set()
    for item in expected:
        if not isinstance(item, (list, tuple)) or len(item) != 4:
            raise ValueError("Invalid expected peer-identity event")
        uid, action, operation, outcome = item
        if (type(uid) is not int or uid <= 0 or not isinstance(action, str) or not action
                or (operation is not None and not isinstance(operation, str))
                or not isinstance(outcome, str) or not outcome):
            raise ValueError("Invalid expected peer-identity event")
        required.add((uid, action, operation, outcome))
    if not required:
        raise ValueError("At least one peer-identity event is required")

    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or info.st_size > MAX_LOG_BYTES):
            raise PermissionError("Unsafe peer-identity evidence log")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(MAX_LOG_BYTES + 1)
        if len(raw) > MAX_LOG_BYTES:
            raise ValueError("Peer-identity evidence log exceeds limit")
    finally:
        os.close(fd)

    observed = set()
    for line in raw.splitlines():
        if not line:
            continue
        record = json.loads(line)
        if (not isinstance(record, dict)
                or not {"uid", "action", "operation_id", "outcome"} <= record.keys()
                or (record["uid"] is not None and type(record["uid"]) is not int)
                or not isinstance(record["action"], str)
                or (record["operation_id"] is not None and not isinstance(record["operation_id"], str))
                or not isinstance(record["outcome"], str)):
            raise ValueError("Invalid peer-identity evidence record")
        observed.add((record.get("uid"), record.get("action"),
                      record.get("operation_id"), record.get("outcome")))
    if not required <= observed:
        raise ValueError("Missing required kernel-peer identity evidence")
    return len(required)
