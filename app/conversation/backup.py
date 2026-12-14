"""Create, verify, and restore a quiesced SORA SQLite database pair."""

import argparse
from contextlib import ExitStack, closing, contextmanager
import ctypes
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time

from app.core.config import unique_object

from .auth import OwnerAuth, auth_path, private_file
from .memory import AUDIT_METADATA, IDENT, MEMORY_TERM_INDEX_VERSION, planning_metadata
from .store import Problem, Store

CHAT = "conversations.sqlite3"
AUTH = "owner.sqlite3"
MANIFEST = "manifest.json"
MANIFEST_MAX_BYTES = 16 * 1024
STAGING = ".sora-staging-"
CHAT_TABLES = (
    "chats", "messages", "events", "model_usage", "owner_memories",
    "memory_terms", "memory_audit", "knowledge_documents", "knowledge_chunks",
)
WORKSPACE_COLUMNS = {
    "security_projects": "id,kind,name,created",
    "security_records": "seq,project,id,kind,parent,data,created",
}
REQUIRED_COLUMNS = {
    "chats": "id,title,created",
    "messages": "seq,id,chat,request,role,text,time,state,error,provider,model",
    "events": "seq,message,event,time",
    "model_usage": "id,message,attempt_index,started,finished,provider_ms,first_ms,app_ms,success,context_messages,context_chars,prompt_tokens,completion_tokens,thinking_tokens,tool_tokens,total_tokens,external_calls,task_category",
    "owner_memories": "id,owner,project,category,topic,content,normalized,share,source,created,updated,expires,version",
    "memory_terms": "term,memory",
    "memory_audit": "id,owner,operation,affected,time",
    "knowledge_documents": "id,name,source,url,version,digest,share,updated",
    "knowledge_chunks": "id,document,ordinal,heading,body",
}


class RecoveryError(ValueError):
    pass


def checked_path(path):
    path = Path(path).expanduser()
    if ".." in path.parts:
        raise RecoveryError("Parent traversal is forbidden")
    path = path.absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise RecoveryError("Symlink paths are forbidden")
    return path


def private_dir(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RecoveryError("Expected an owner-only directory")


def external_path(path):
    path = checked_path(path)
    if any(part.name.startswith(STAGING) for part in (path, *path.parents)):
        raise RecoveryError("Staging directories are not published backups")
    if any(os.path.lexists(part / ".git") for part in (path, *path.parents)):
        raise RecoveryError("Backup and restore paths must be outside Git worktrees")
    return path


def fresh_destination(path):
    path = external_path(path)
    private_dir(path.parent)
    if path.exists():
        raise FileExistsError("Destination already exists")
    return path


def connect(path, options):
    db = sqlite3.connect(path.as_uri() + "?" + options, uri=True, timeout=0)
    try:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        db.execute("PRAGMA trusted_schema=OFF")
    except BaseException:
        db.close()
        raise
    return db


def verify_database(path, kind):
    private_file(path)
    with closing(connect(path, "mode=ro&immutable=1")) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RecoveryError("SQLite integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RecoveryError("SQLite foreign key check failed")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != (1 if kind == CHAT else 0):
            raise RecoveryError("Unsupported database version")
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if kind == CHAT:
            if not set(CHAT_TABLES).union({"knowledge_index"}) <= tables:
                raise RecoveryError("Missing conversation schema")
            for table, columns in REQUIRED_COLUMNS.items():
                observed = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                if not set(columns.split(",")) <= observed:
                    raise RecoveryError("Incomplete conversation schema")
                if (table == "memory_audit" and observed.intersection(AUDIT_METADATA)
                        and not set(AUDIT_METADATA) <= observed):
                    raise RecoveryError("Incomplete memory revision history schema")
                if table == "owner_memories" and "planning" in observed:
                    for project, category, share, source, raw in db.execute(
                            """SELECT project,category,share,source,planning FROM owner_memories
                               WHERE planning IS NOT NULL"""):
                        try:
                            if (not IDENT.fullmatch(project) or category not in {"goal", "task"}
                                    or share != 0 or source not in {"owner-cli", "owner-feedback"}):
                                raise ValueError
                            planning_metadata(raw, None)
                        except (ValueError, TypeError, RecursionError):
                            raise RecoveryError("Invalid private planning metadata") from None
            counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in CHAT_TABLES}
            if tables.intersection(WORKSPACE_COLUMNS):
                for table, columns in WORKSPACE_COLUMNS.items():
                    observed = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                    if not set(columns.split(",")) <= observed:
                        raise RecoveryError("Incomplete workspace schema")
                    counts[table] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            if "knowledge_pack_retirements" in tables:
                columns = {row[1] for row in db.execute("PRAGMA table_info(knowledge_pack_retirements)")}
                if not {"document", "retired_at"} <= columns:
                    raise RecoveryError("Incomplete knowledge pack retirement schema")
                counts["knowledge_pack_retirements"] = db.execute(
                    "SELECT count(*) FROM knowledge_pack_retirements").fetchone()[0]
            if "agent_tasks" in tables:
                columns = {row[1] for row in db.execute("PRAGMA table_info(agent_tasks)")}
                if not {"id", "project", "finding", "owner", "expires", "plan", "grants", "checkpoints", "active"} <= columns:
                    raise RecoveryError("Incomplete task schema")
                counts["agent_tasks"] = db.execute("SELECT count(*) FROM agent_tasks").fetchone()[0]
            # Old backups do not contain a marker; their original manifest still verifies.
            if "memory_term_index" in tables:
                if db.execute("SELECT singleton, version FROM memory_term_index").fetchall() != [
                    (1, MEMORY_TERM_INDEX_VERSION)
                ]:
                    raise RecoveryError("Invalid memory term index metadata")
                counts["memory_term_index"] = 1
            counts["streaming"] = db.execute("SELECT count(*) FROM messages WHERE state='streaming'").fetchone()[0]
        else:
            if not {"owner", "sessions", "failures"} <= tables:
                raise RecoveryError("Missing authentication schema")
            owner = db.execute("SELECT id, salt, verifier FROM owner").fetchall()
            if (len(owner) != 1 or owner[0][0] != 1
                    or any(type(value) is not bytes or len(value) != size
                           for value, size in zip(owner[0][1:], (32, 64)))):
                raise RecoveryError("Missing or invalid owner record")
            if db.execute("""SELECT 1 FROM sessions WHERE typeof(digest) <> 'blob'
                          OR length(digest) <> 32 OR typeof(expires) <> 'integer' LIMIT 1""").fetchone():
                raise RecoveryError("Invalid session records")
            if db.execute("SELECT 1 FROM failures WHERE typeof(at) <> 'integer' LIMIT 1").fetchone():
                raise RecoveryError("Invalid login failure records")
            counts = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("owner", "sessions", "failures")}
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        size = os.fstat(source.fileno()).st_size
    return {"user_version": version, "bytes": size, "sha256": digest, "rows": counts}


def inspect_backup(path):
    private_dir(path.parent)
    private_dir(path)
    if {file.name for file in path.iterdir()} != {CHAT, AUTH, MANIFEST}:
        raise RecoveryError("Incomplete backup or unexpected files")
    manifest_file = path / MANIFEST
    private_file(manifest_file)
    with manifest_file.open("rb") as stream:
        raw = stream.read(MANIFEST_MAX_BYTES + 1)
    if len(raw) > MANIFEST_MAX_BYTES:
        raise RecoveryError("Backup manifest exceeds the 16 KiB size limit")
    manifest = json.loads(raw, object_pairs_hook=unique_object)
    if (not isinstance(manifest, dict) or set(manifest) != {"format", "created_utc", "databases"}
            or type(manifest["format"]) is not int or manifest["format"] != 1):
        raise RecoveryError("Unsupported backup manifest")
    if not isinstance(manifest["created_utc"], str):
        raise RecoveryError("Invalid backup timestamp")
    try:
        utc_offset = datetime.fromisoformat(manifest["created_utc"]).utcoffset()
    except ValueError:
        raise RecoveryError("Invalid backup timestamp") from None
    if utc_offset != timedelta(0):
        raise RecoveryError("Expected a UTC backup timestamp")
    observed = {kind: verify_database(path / kind, kind) for kind in (CHAT, AUTH)}
    if json.dumps(observed, sort_keys=True) != json.dumps(manifest["databases"], sort_keys=True):
        raise RecoveryError("Backup metadata or checksum mismatch")
    return manifest


def verify(path):
    return inspect_backup(external_path(path))


@contextmanager
def quiesced_sources(chat):
    owner = checked_path(auth_path(chat))
    for database in (chat, owner):
        private_dir(database.parent)
        private_file(database)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(database) + suffix)
            if os.path.lexists(sidecar):
                private_file(sidecar)
                if suffix == "-journal" and sidecar.stat().st_size:
                    raise RecoveryError("Source has a rollback journal. Recover it with SQLite before backup")
    lock = Path(str(chat) + ".lock")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "rb") as handle, ExitStack() as stack:
        private_file(lock)
        info = os.fstat(handle.fileno())
        if (info.st_dev, info.st_ino) != (lock.stat().st_dev, lock.stat().st_ino):
            raise RecoveryError("Source lock changed")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for database in (chat, owner):
                conn = stack.enter_context(closing(connect(database, "mode=rw")))
                conn.execute("BEGIN IMMEDIATE")
        except (BlockingIOError, sqlite3.OperationalError):
            raise RecoveryError("Source is busy or unavailable. Stop SORA, its proxy and other database users") from None
        yield {CHAT: chat, AUTH: owner}


def snapshot(source, target):
    target.touch(mode=0o600, exist_ok=False)
    deadline = time.monotonic() + 60

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError("SQLite snapshot exceeded its time limit")

    with (closing(connect(source, "mode=ro")) as reader,
          closing(connect(target, "mode=rw")) as writer):
        reader.backup(writer, pages=256, progress=progress)
        if writer.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise RecoveryError("Could not finalize a standalone SQLite snapshot")


def sync_path(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(stage, destination, files):
    for file in files:
        sync_path(file)
    for directory in sorted({file.parent for file in files} | {stage}, key=lambda path: -len(path.parts)):
        sync_path(directory)
    # Linux renameat2 with RENAME_NOREPLACE. Preserve even an empty existing destination.
    try:
        rename = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise RecoveryError("Atomic publication requires Linux renameat2") from None
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(stage), -100, os.fsencode(destination), 1) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    sync_path(destination.parent)


def create(database, destination):
    destination = fresh_destination(destination)
    source = checked_path(database)
    with tempfile.TemporaryDirectory(prefix=STAGING, dir=destination.parent) as temp:
        stage = Path(temp)
        with quiesced_sources(source) as sources:
            timestamp = datetime.now(timezone.utc).isoformat()
            for kind, path in sources.items():
                snapshot(path, stage / kind)
        manifest = {"format": 1, "created_utc": timestamp, "databases": {
            kind: verify_database(stage / kind, kind) for kind in (CHAT, AUTH)
        }}
        fd = os.open(stage / MANIFEST, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2, sort_keys=True)
            stream.write("\n")
        inspect_backup(stage)
        publish(stage, destination, [stage / name for name in (CHAT, AUTH, MANIFEST)])
    return manifest


def restore(backup, destination):
    backup = external_path(backup)
    destination = fresh_destination(destination)
    if backup in destination.parents:
        raise RecoveryError("Restore cannot write inside the backup")
    manifest = inspect_backup(backup)
    with tempfile.TemporaryDirectory(prefix=STAGING, dir=destination.parent) as temp:
        stage = Path(temp)
        chat = stage / CHAT
        owner = auth_path(chat)
        owner.parent.mkdir(mode=0o700)
        for kind, target in ((CHAT, chat), (AUTH, owner)):
            target.touch(mode=0o600, exist_ok=False)
            shutil.copyfile(backup / kind, target)
            if verify_database(target, kind) != manifest["databases"][kind]:
                raise RecoveryError("Staged copy differs from backup")
        store = Store(chat)  # Apply normal startup repairs on the staged copy.
        OwnerAuth(owner).revoke()
        chat_rows = verify_database(chat, CHAT)["rows"]
        expected = dict(manifest["databases"][CHAT]["rows"])
        expected["events"] += expected["streaming"]
        expected["streaming"] = 0
        for table in (*WORKSPACE_COLUMNS, "agent_tasks"):
            expected.setdefault(table, 0)
        if store.memory_terms_rebuilt is not None:
            expected["memory_terms"] = store.memory_terms_rebuilt
            expected["memory_term_index"] = 1
        owner_rows = verify_database(owner, AUTH)["rows"]
        if chat_rows != expected or owner_rows["sessions"] != 0:
            raise RecoveryError("Restored data or session state did not verify")
        publish(stage, destination, [chat, owner])
    return {"conversation_database": str(destination / CHAT), "rows": chat_rows,
            "revoked_sessions": manifest["databases"][AUTH]["rows"]["sessions"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    backup = commands.add_parser("create")
    backup.add_argument("--db", type=Path, default=Path(os.environ.get(
        "MY_AGENT_DB", Path.home() / ".local/share/my-agent/conversations.sqlite3")))
    backup.add_argument("--output", type=Path, required=True)
    backup.add_argument("--quiesced", action="store_true", required=True,
                        help="Confirm SORA, the trusted proxy and all other database users are stopped")
    commands.add_parser("verify").add_argument("backup", type=Path)
    recovery = commands.add_parser("restore")
    recovery.add_argument("backup", type=Path)
    recovery.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.command == "create":
            result = create(args.db, args.output)
        elif args.command == "verify":
            result = verify(args.backup)
        else:
            result = restore(args.backup, args.output)
    except RecoveryError as error:
        raise SystemExit(str(error)) from None
    except (ValueError, OSError, RuntimeError, sqlite3.Error, Problem) as error:
        raise SystemExit(f"Recovery operation failed ({type(error).__name__}). Check the runbook, file integrity and permissions.") from None
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
