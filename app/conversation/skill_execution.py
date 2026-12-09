"""Owner-local planning, approval and execution of fixed, read-only tools."""
import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

from .auth import private_directory, private_file
from .skills import Registry
from .tool_policy import ToolPolicy
from .workspace_tools import (
    ARTIFACT_NAMES, MAX_OUTPUT, PROFILES, READ_PERMISSION, TOOLS, TOOL_SECONDS, private_dir,
    valid_arguments, valid_output,
)

WORKER = Path(__file__).with_name("workspace_tools.py").resolve()
GRANT_SECONDS = 900
POLICY = ToolPolicy(TOOLS)


class ExecutionError(Exception):
    pass


def operation_id(value):
    try:
        if str(uuid.UUID(value)) == value:
            return value
    except (ValueError, AttributeError):
        pass
    raise ExecutionError("invalid_operation_id")


@dataclass(frozen=True)
class Plan:
    operation: str
    owner: int
    skill: str
    workspace: str
    device: int
    inode: int
    path: str
    steps: tuple[str, ...]
    version: int = 1
    artifact_sha256: str | None = None

    def digest(self):
        fields = asdict(self)
        if self.artifact_sha256 is None:
            del fields["artifact_sha256"]
        return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def workspace_fd(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        private_dir(fd, os.getuid())
        yield fd
    finally:
        os.close(fd)


def plan_task(registry, intent, workspace, path, operation, *, artifact_sha256=None):
    if os.getuid() == 0:
        raise ExecutionError("non_root_owner_required")
    skill = registry.select(intent)
    entry = registry.entries.get(skill, {})
    steps = tuple(entry.get("execution", ()))
    if not steps or steps != PROFILES.get(skill):
        raise ExecutionError("no_supported_execution_profile")
    if not valid_plan_input(steps, path, artifact_sha256):
        raise ExecutionError("invalid_workspace_path_or_checksum")
    root = Path(workspace).resolve(strict=True)
    with workspace_fd(root) as fd:
        info = os.fstat(fd)
    return Plan(operation_id(operation), os.getuid(), skill, str(root),
                info.st_dev, info.st_ino, path, steps, artifact_sha256=artifact_sha256)


@dataclass(frozen=True)
class Approval:
    plan: Plan
    digest: str
    permissions: frozenset[str]
    defensive_scope: bool

    def permits(self, owner_id, tool, operation_id):
        return (self.defensive_scope is True and READ_PERMISSION in self.permissions
                and self.plan.owner == os.getuid() != 0 and owner_id == str(self.plan.owner)
                and self.plan.operation == operation_id and tool in self.plan.steps
                and isinstance(self.digest, str) and re.fullmatch(r"[0-9a-f]{64}", self.digest)
                and hmac.compare_digest(self.digest, self.plan.digest()))


class Journal:
    """Separate owner-private SQLite ledger. No tool arguments or content in audit events."""

    def __init__(self, root):
        root = Path(root).absolute()
        private_directory(root)
        self.path = root / "skill-execution.sqlite3"
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        os.close(fd)
        private_file(self.path)
        if self.path.stat().st_nlink != 1:
            raise ExecutionError("private_journal_required")
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, skill TEXT NOT NULL,
                status TEXT NOT NULL, cancel INTEGER NOT NULL DEFAULT 0, result TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS audit(
                seq INTEGER PRIMARY KEY, operation TEXT NOT NULL, event TEXT NOT NULL,
                tool TEXT, timestamp INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS conversation_grants(
                operation TEXT PRIMARY KEY, conversation TEXT NOT NULL,
                plan TEXT NOT NULL, digest TEXT NOT NULL, expires INTEGER NOT NULL)""")

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            yield db

    @staticmethod
    def record(db, operation, event, tool=None):
        db.execute("INSERT INTO audit(operation,event,tool,timestamp) VALUES(?,?,?,?)",
                   (operation, event, tool, int(time.time())))

    def reserve(self, plan):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT fingerprint,status,result FROM tasks WHERE id=?", (plan.operation,)).fetchone()
            if row:
                if row[0] != plan.digest():
                    raise ExecutionError("operation_id_conflict")
                return (json.loads(row[2]) if row[2] else
                        {"operation": plan.operation, "status": row[1]}) | {"replayed": True}
            db.execute("INSERT INTO tasks(id,fingerprint,skill,status) VALUES(?,?,?,'running')",
                       (plan.operation, plan.digest(), plan.skill))
            self.record(db, plan.operation, "reserved")
        return None

    def status(self, operation):
        with self.connection() as db:
            row = db.execute("SELECT status,cancel,result FROM tasks WHERE id=?", (operation,)).fetchone()
        if row is None:
            raise ExecutionError("operation_not_found")
        return json.loads(row[2]) if row[2] else {"operation": operation, "status": row[0],
                                                  "cancel_requested": bool(row[1])}

    def cancel(self, operation):
        with self.connection() as db:
            if db.execute("""UPDATE tasks SET cancel=1 WHERE id=? AND status='running'
                          AND cancel=0""", (operation,)).rowcount:
                self.record(db, operation, "cancel_requested")
        return self.status(operation)

    def cancelled(self, operation):
        with self.connection() as db:
            return bool(db.execute("SELECT cancel FROM tasks WHERE id=?", (operation,)).fetchone()[0])

    def event(self, operation, event, tool=None):
        with self.connection() as db:
            self.record(db, operation, event, tool)

    def grant(self, plan, approval, conversation):
        operation_id(conversation)
        check_approval(plan, approval)
        expires = int(time.time()) + GRANT_SECONDS
        with self.connection() as db:
            db.execute("""UPDATE conversation_grants SET plan='',digest=''
                WHERE expires<=? AND plan<>''""", (int(time.time()),))
            if not db.execute("INSERT OR IGNORE INTO conversation_grants VALUES(?,?,?,?,?)",
                              (plan.operation, conversation, json.dumps(asdict(plan)),
                               approval.digest, expires)).rowcount:
                raise ExecutionError("conversation_grant_exists")
            self.record(db, plan.operation, "conversation_granted")
        return expires

    def conversation_grant(self, operation, conversation):
        with self.connection() as db:
            row = db.execute("""SELECT plan,digest FROM conversation_grants
                WHERE operation=? AND conversation=? AND expires>?""",
                             (operation, conversation, int(time.time()))).fetchone()
        if row is None:
            return None
        data = json.loads(row[0])
        plan = Plan(**(data | {"steps": tuple(data["steps"])}))
        if plan.operation != operation:
            raise ExecutionError("invalid_conversation_grant")
        return plan, Approval(plan, row[1], frozenset({READ_PERMISSION}), True)

    def finish(self, result):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            operation = result["operation"]
            if db.execute("SELECT cancel FROM tasks WHERE id=?", (operation,)).fetchone()[0]:
                result["status"] = "cancelled"
                result["reason"] = "cancelled"
            db.execute("UPDATE tasks SET status=?,result=? WHERE id=?",
                       (result["status"], json.dumps(result), operation))
            self.record(db, operation, result["status"])


def invoke(tool, fd, path, cancelled, *, expected_sha256=None, timeout=TOOL_SECONDS):
    if cancelled():
        raise ExecutionError("cancelled")
    args = {"path": path, "expected_sha256": expected_sha256}
    if not valid_arguments(tool, args):
        raise ExecutionError("invalid_tool_input")
    deadline = time.monotonic() + min(timeout, TOOL_SECONDS)
    with tempfile.TemporaryFile() as arguments, tempfile.TemporaryFile() as output:
        arguments.write(json.dumps(args).encode())
        arguments.seek(0)
        process = subprocess.Popen([sys.executable, "-I", "-B", str(WORKER), tool, str(fd)],
                                   stdin=arguments, stdout=output, stderr=subprocess.DEVNULL,
                                   pass_fds=(fd,), cwd="/", env={"LANG": "C.UTF-8"})
        try:
            while True:
                if cancelled():
                    raise ExecutionError("cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ExecutionError("tool_timeout")
                try:
                    status = process.wait(timeout=min(0.05, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if status:
                raise ExecutionError("tool_failed")
            output.seek(0)
            raw = output.read(MAX_OUTPUT + 1)
            if len(raw) > MAX_OUTPUT:
                raise ExecutionError("tool_output_limit")
            result = json.loads(raw)
            if not valid_output(tool, result):
                raise ExecutionError("invalid_tool_output")
            return result
        finally:
            if process.poll() is None:
                process.kill()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass


def valid_plan_input(steps, path, sha256):
    args = {"path": path, "expected_sha256": sha256}
    return all(valid_arguments(tool, args) for tool in steps)


def check_approval(plan, approval):
    operation_id(plan.operation)
    if (plan.version != 1 or plan.steps != PROFILES.get(plan.skill)
            or not valid_plan_input(plan.steps, plan.path, plan.artifact_sha256) or approval.plan != plan
            or not all(POLICY.authorize(tool, str(plan.owner), plan.operation, approval).allowed
                       for tool in plan.steps)):
        raise ExecutionError("permission_or_approval_required")


def execute(plan, approval, journal, *, dispatch=invoke, stop_requested=None):
    try:
        check_approval(plan, approval)
    except ExecutionError:
        journal.event(operation_id(plan.operation), "denied")
        raise
    previous = journal.reserve(plan)
    if previous is not None:
        return previous
    result = {"operation": plan.operation, "skill": plan.skill, "status": "completed", "steps": []}

    def cancelled():
        return (stop_requested is not None and stop_requested()) or journal.cancelled(plan.operation)

    expected = plan.artifact_sha256
    try:
        with workspace_fd(plan.workspace) as fd:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != (plan.device, plan.inode):
                raise ExecutionError("workspace_changed")
            for tool in plan.steps:
                if cancelled():
                    raise ExecutionError("cancelled")
                if not POLICY.authorize(tool, str(plan.owner), plan.operation, approval).allowed:
                    raise ExecutionError("permission_or_approval_required")
                journal.event(plan.operation, "tool_started", tool)
                output = dispatch(tool, fd, plan.path, cancelled, expected_sha256=expected)
                if (not valid_output(tool, output)
                        or (tool in ARTIFACT_NAMES and output["sha256"] != expected)):
                    raise ExecutionError("invalid_tool_output")
                expected = output.get("sha256")
                result["steps"].append({"tool": tool, "output": output})
                journal.event(plan.operation, "tool_completed", tool)
            if stop_requested is not None and stop_requested():
                raise ExecutionError("cancelled")
    except KeyboardInterrupt:
        result.update(status="cancelled", reason="cancelled")
    except ExecutionError as error:
        # Even an adapter error is kept out of the audit and result unless allowlisted.
        code = str(error)
        allowed = {"cancelled", "tool_timeout", "tool_failed", "tool_output_limit",
                   "invalid_tool_input", "invalid_tool_output", "workspace_changed", "permission_or_approval_required"}
        result.update(status="cancelled" if code == "cancelled" else "failed",
                      reason=code if code in allowed else "tool_failed")
    except Exception:
        result.update(status="failed", reason="tool_failed")
    journal.finish(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".sora-skills")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("discover").add_argument("--intent")
    for name in ("plan", "run", "grant"):
        command = commands.add_parser(name)
        command.add_argument("intent")
        command.add_argument("workspace", type=Path)
        command.add_argument("path")
        command.add_argument("--operation", required=True)
        command.add_argument("--artifact-sha256")
        if name in ("run", "grant"):
            command.add_argument("--approve-plan", required=True)
            command.add_argument("--allow-workspace-read", action="store_true")
            command.add_argument("--confirm-defensive-scope", action="store_true")
        if name == "grant":
            command.add_argument("--conversation", required=True)
    for name in ("status", "cancel"):
        commands.add_parser(name).add_argument("operation")
    args = parser.parse_args()
    try:
        if args.command == "discover":
            result = Registry().discover(args.intent)
        elif args.command in ("status", "cancel"):
            journal = Journal(args.state_dir)
            operation = operation_id(args.operation)
            result = getattr(journal, args.command)(operation)
        else:
            plan = plan_task(Registry(), args.intent, args.workspace, args.path, args.operation,
                             artifact_sha256=args.artifact_sha256)
            if args.command == "plan":
                result = asdict(plan) | {"approval_digest": plan.digest(), "permissions": [READ_PERMISSION]}
            else:
                permissions = frozenset({READ_PERMISSION}) if args.allow_workspace_read else frozenset()
                approval = Approval(plan, args.approve_plan, permissions, args.confirm_defensive_scope)
                journal = Journal(args.state_dir)
                if args.command == "grant":
                    expires = journal.grant(plan, approval, args.conversation)
                    result = {"operation": plan.operation, "conversation": args.conversation,
                              "expires": expires, "command": f"/skill {plan.operation}"}
                else:
                    result = execute(plan, approval, journal)
        print(json.dumps(result, indent=2))
        return int(isinstance(result, dict) and result.get("status") in {"failed", "cancelled"})
    except ExecutionError as error:
        print(str(error), file=sys.stderr)
    except (OSError, ValueError, sqlite3.Error):
        print("skill_operation_failed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
