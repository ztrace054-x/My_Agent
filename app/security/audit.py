"""Local, transactional approval history with hash-chain verification."""
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

GENESIS = "0" * 64
SCHEMA = """CREATE TABLE events (
    operation TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL
)"""


class AuditError(RuntimeError):
    """Audit storage is unavailable or inconsistent."""


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def create_schema(connection: sqlite3.Connection) -> None:
    connection.execute(SCHEMA)
    connection.execute("CREATE TABLE chain_head (count INTEGER, digest TEXT)")
    connection.execute("INSERT INTO chain_head VALUES (0, ?)", (GENESIS,))
    connection.execute("PRAGMA user_version = 1")
    connection.commit()


class ApprovalAudit:
    def __init__(self, path: Path):
        self.path = path
        self._opened = False

    @contextmanager
    def transaction(self):
        connection = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                if self._opened:
                    raise FileExistsError
                with self.path.open("xb") as new_file:
                    os.fchmod(new_file.fileno(), 0o600)
                    connection = sqlite3.connect(self.path)
                    create_schema(connection)
            except FileExistsError:
                connection = sqlite3.connect(self.path.absolute().as_uri() + "?mode=rw", uri=True)
            self._opened = True
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
        except (OSError, sqlite3.Error, ValueError) as error:
            raise AuditError("Approval audit unavailable or invalid") from error
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def validate(connection: sqlite3.Connection) -> tuple[int, str]:
        if connection.execute("PRAGMA user_version").fetchone() != (1,):
            raise AuditError("Invalid audit schema version")
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise AuditError("Invalid audit database")
        count, previous = 0, GENESIS
        for operation, payload, recorded in connection.execute(
            "SELECT operation, payload, digest FROM events ORDER BY rowid"
        ):
            event = json.loads(payload)
            count += 1
            if (
                not isinstance(event, dict)
                or event.get("sequence") != count
                or event.get("operation") != operation
                or event.get("previous") != previous
                or digest(payload) != recorded
            ):
                raise AuditError("Invalid approval audit chain")
            previous = recorded
        if connection.execute("SELECT count, digest FROM chain_head").fetchall() != [(count, previous)]:
            raise AuditError("Audit head mismatch")
        return count, previous

    def verify(self) -> int:
        with self.transaction() as connection:
            count, _ = self.validate(connection)
            return count

    def record(self, operation: str, event: dict) -> None:
        with self.transaction() as connection:
            count, previous = self.validate(connection)
            self.append(connection, count, previous, operation, event)

    @staticmethod
    def append(connection, count, previous, operation, event) -> tuple[int, str]:
        payload = canonical({
            **event, "operation": operation, "sequence": count + 1, "previous": previous,
        })
        head = (count + 1, digest(payload))
        connection.execute("INSERT INTO events VALUES (?, ?, ?)", (operation, payload, head[1]))
        connection.execute("UPDATE chain_head SET count = ?, digest = ?", head)
        return head
