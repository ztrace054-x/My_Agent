"""Protected, size-bounded metadata log for the socket service."""
import os
import stat
from datetime import UTC, datetime
from threading import Lock

from app.security.audit import canonical
from app.workflows.durable_review import OPERATION


class ReviewEvents:
    limit = 512 * 1024

    def __init__(self, state):
        self.path = state / "security-events.jsonl"
        self.previous = state / "security-events.previous.jsonl"
        self.lock = Lock()

    def write(self, uid, action, operation, outcome):
        if not isinstance(action, str) or action not in ("submit", "preview", "decide", "draft"):
            action, operation = "unknown", None
        if not isinstance(operation, str) or not OPERATION.fullmatch(operation):
            operation = None
        record = canonical({
            "timestamp": datetime.now(UTC).isoformat(), "uid": uid, "action": action,
            "operation_id": operation, "outcome": outcome,
        }).encode() + b"\n"
        with self.lock:
            flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(self.path, flags, 0o600)
            with os.fdopen(fd, "ab") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                        or info.st_uid != os.geteuid() or info.st_nlink != 1):
                    raise PermissionError("Unsafe security log")
                if info.st_size + len(record) <= self.limit:
                    stream.write(record)
                    stream.flush()
                    os.fsync(stream.fileno())
                    return
            os.replace(self.path, self.previous)
            with self.path.open("xb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(record)
                stream.flush()
                os.fsync(stream.fileno())
            directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
