"""Opt-in audit verification against a separately protected local checkpoint."""
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.security.audit import ApprovalAudit, AuditError, canonical

try:
    import fcntl
except ImportError:
    fcntl = None


def publish(path: Path, write, *, replace: bool = False) -> None:
    """Publish only complete files, exclusively unless updating a checkpoint."""
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            write(file)
            file.flush()
            os.fsync(file.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class CheckpointAudit(ApprovalAudit):
    def __init__(self, path: Path, checkpoint: Path):
        super().__init__(path)
        try:
            self.checkpoint = checkpoint.resolve()
            database = path.resolve()
        except (OSError, RuntimeError, ValueError) as error:
            raise AuditError("Cannot resolve audit paths") from error
        self.lock_path = self.checkpoint.with_name(self.checkpoint.name + ".lock")
        if database in (self.checkpoint, self.lock_path):
            raise AuditError("Database and checkpoint must be separate")
        self._opened = True  # Phase 05 never creates an absent database implicitly.

    @contextmanager
    def transaction(self):
        """Acquire the checkpoint lock before SQLite and release it after SQLite closes."""
        if fcntl is None:
            raise AuditError("Checkpoint locking unavailable")
        try:
            fd = os.open(
                self.lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
            )
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                        or info.st_uid != os.geteuid() or info.st_nlink != 1):
                    raise AuditError("Unsafe checkpoint lock file")
                fcntl.flock(fd, fcntl.LOCK_EX)
                with super().transaction() as connection:
                    yield connection
            finally:
                os.close(fd)
        except (OSError, ValueError) as error:
            raise AuditError("Checkpoint locking or storage failed") from error

    @staticmethod
    def encoded(head: tuple[int, str]) -> bytes:
        return canonical({"version": 1, "count": head[0], "digest": head[1]}).encode()

    def checked_head(self, connection: sqlite3.Connection) -> tuple[int, str]:
        head = self.validate(connection)
        with self.checkpoint.open("rb") as file:
            if file.read(513) != self.encoded(head):
                raise AuditError("Audit checkpoint mismatch")
        return head

    def enroll(self) -> int:
        """Pin an explicitly trusted existing database without replacing a pin."""
        with self.transaction() as connection:
            head = self.validate(connection)
            publish(self.checkpoint, lambda file: file.write(self.encoded(head)))
            return head[0]

    def verify(self) -> int:
        with self.transaction() as connection:
            return self.checked_head(connection)[0]

    def record(self, operation: str, event: dict) -> None:
        with self.transaction() as connection:
            self.append_checked(connection, self.checked_head(connection), operation, event)

    def append_checked(self, connection, verified_head, operation, event):
        """Append within the caller's already verified checkpoint transaction."""
        head = self.append(connection, *verified_head, operation, event)
        # Publication and SQLite commit are separate. An interruption blocks use.
        publish(self.checkpoint, lambda file: file.write(self.encoded(head)), replace=True)

    def copy_verified(self, destination: Path) -> int:
        """Copy a coherent, pinned snapshot to a new file."""
        with self.transaction() as connection:
            head = self.checked_head(connection)

            def snapshot(file):
                source_uri = self.path.absolute().as_uri() + "?mode=ro"
                with closing(sqlite3.connect(source_uri, uri=True)) as source:
                    with closing(sqlite3.connect(file.name)) as target:
                        source.backup(target)
                        if self.checked_head(target) != head:
                            raise AuditError("Backup checkpoint mismatch")

            publish(destination, snapshot)
            return head[0]
