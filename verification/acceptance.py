"""Exercise the Phase 08A matrix against disposable state and real Linux logins."""
import argparse
import json
import os
import pwd
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from app.review_client import call
from app.review_service import LIMIT
from app.security.audit import canonical
from app.security.checkpoint import CheckpointAudit
from app.security.reviewer_auth import peer_uid
from verification.identity_evidence import verify_peer_identity_events
from verification.isolation import ancestors, checked_path, fixture, metadata, tree
from verification.k1_result import K1_NODE, classify_k1

MATRIX = ["A1", "A2", "F1", "F2", "F3", "K1", "K2", "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "I1", "I2", "I3", "I4", "L1", "L2", "L3", "L4"]
MARKER = "phase08-synthetic-marker"


def require(condition):
    if not condition:
        raise ValueError("Unexpected acceptance result")


def subprocess_detail(error):
    """Publish fixed labels and exit status only. Child streams may contain evidence."""
    args = error.cmd if isinstance(error.cmd, (list, tuple)) else []
    step = "child"
    if "--helper" in args:
        index = args.index("--helper") + 1
        if index < len(args) and args[index] in (
            "access", "identity_evidence", "request", "integrity", "invalid_frame", "expired",
        ):
            step = args[index]
    elif "-c" in args:
        step = "identity_probe"
    stderr = error.stderr or ""
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    lines = stderr.splitlines()
    last = lines[-1] if lines else ""
    reason = "child_exit"
    if last == "ValueError: Missing required kernel-peer identity evidence":
        reason = "missing_peer_event"
    elif last.startswith("PermissionError:"):
        reason = "permission_denied"
    elif last.startswith("ModuleNotFoundError:"):
        reason = "module_unavailable"
    elif last.startswith("setpriv:"):
        reason = "setpriv_failure"
    return {"step": step, "exit_code": error.returncode, "reason": reason}


def helper(command, state, endpoint, service_uid):
    data = json.load(sys.stdin)
    if command == "request":
        return call(str(endpoint), data, service_uid=service_uid)
    if command == "invalid_frame":
        # Parser acceptance cases use synthetic validation input only.
        frames = {"json": b"{\n", "duplicate": b'{"x":1,"x":2}\n',
                  "nonfinite": b'{"x":NaN}\n', "oversize": b" " * LIMIT + b"\n"}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(str(endpoint))
            require(peer_uid(client) == service_uid)
            client.sendall(frames[data])
            with client.makefile("rb") as stream:
                return json.loads(stream.readline())
    if command == "access":
        target = state / ".acceptance-access.tmp"
        with target.open("x") as stream:
            stream.write(canonical(data))
        target.chmod(0o600)
        target.replace(state / "access.json")
        return {}
    if command == "expired":
        records = (state / "security-events.jsonl").read_text().splitlines()
        last = json.loads(records[-1])
        require((last["action"], last["operation_id"], last["uid"], last["outcome"])
                == ("decide", data[0], data[1], "expired"))
        return {}
    if command == "identity_evidence":
        return {"matched": verify_peer_identity_events(state / "security-events.jsonl", data)}
    if command == "integrity":
        from app.workflows.durable_review import DurableReview
        audit = CheckpointAudit(state / "ledger.sqlite3", state / "checkpoint.json")
        count = audit.verify()
        if data:
            op, uid = data
            review = DurableReview(audit, state)
            with audit.transaction() as connection:
                pending = review.event(connection, "v6:request:" + op)
                require(pending["submitter_uid"] == uid)
                from app.security.audit import digest
                observation = json.loads((state / (op + ".json")).read_text())
                require(MARKER not in observation and digest(observation) == pending["evidence_sha256"])
                require(review.policy(pending["asset_id"]) == pending["policy_sha256"])
            content = (state / "security-events.jsonl").read_text()
            require(MARKER not in content)
            require(any(
                record["uid"] == uid and record["operation_id"] == op and record["outcome"] == "pending"
                for record in map(json.loads, content.splitlines())
            ))
        return {"events": count}
    raise ValueError("Unknown helper command")


class Acceptance:
    def __init__(self, path):
        self.path = path
        self.config = fixture(path)
        self.roles = self.config["roles"]
        self.project = checked_path(self.config["project"])
        self.python = checked_path(self.config["venv"]) / "bin" / "python"
        self.state = checked_path(self.config["state"])
        self.endpoint = checked_path(self.config["socket"])
        self.gid = self.config["socket_gid"]
        self.service_uid = self.roles["service"]["uid"]
        self.process = self.pid = self.snapshot = None
        self.results = {name: "NOT RUN" for name in MATRIX}
        self.pidfd = None
        self.current = "A1"

    def command(self, role, *args, supplementary_groups=None):
        identity = self.roles[role]
        if supplementary_groups is None:
            account = pwd.getpwuid(identity["uid"]).pw_name
            prefix = ["runuser", "-u", account, "--"]
        else:
            groups = sorted({identity["gid"], *supplementary_groups})
            if (not supplementary_groups or any(type(gid) is not int or gid < 1 for gid in groups)
                    or self.gid not in groups):
                raise ValueError("Invalid temporary supplementary-group fixture")
            # setpriv changes only this child process; no account or group database is modified.
            prefix = ["setpriv", "--reuid", str(identity["uid"]), "--regid", str(identity["gid"]),
                      "--groups", ",".join(map(str, groups)), "--bounding-set=-all",
                      "--inh-caps=-all", "--ambient-caps=-all", "--no-new-privs"]
        return [*prefix, str(self.python), *map(str, args)]

    def as_role(self, role, *args, data=None, parse=True, supplementary_groups=None):
        result = subprocess.run(
            self.command(role, "-B", *args, supplementary_groups=supplementary_groups),
            cwd=self.project, text=True, input=canonical(data), capture_output=True,
            check=True, timeout=120,
        )
        return json.loads(result.stdout) if parse else None

    def action(self, role, command, data=None, *, supplementary_groups=None):
        return self.as_role(
            role, "-m", "verification.acceptance", "--helper", command,
            "--state", self.state, "--socket", self.endpoint,
            "--service-uid", self.service_uid, data=data,
            supplementary_groups=supplementary_groups,
        )

    def request(self, role, expected, action, *, supplementary_groups=None, **fields):
        response = self.action(
            role, "request", {"action": action, **fields},
            supplementary_groups=supplementary_groups,
        )
        require(response["status"] == expected)
        return response

    def second_reviewer(self, operation, original):
        """Prove a distinct allowlisted reviewer cannot open another reviewer's operation."""
        alternate = self.roles["outsider"]
        try:
            self.action("service", "access", {
                "reviewers": original["reviewers"] + [alternate["uid"]],
                "submitters": original["submitters"],
            })
            actual = self.as_role(
                "outsider", "-c",
                "import json, os; print(json.dumps([os.geteuid(), os.getegid(), sorted(os.getgroups())]))",
                supplementary_groups=[self.gid],
            )
            require(actual == [alternate["uid"], alternate["gid"], sorted({alternate["gid"], self.gid})])
            self.request(
                "outsider", "blocked", "preview", operation_id=operation,
                supplementary_groups=[self.gid],
            )
            self.action("service", "identity_evidence", [
                [alternate["uid"], "preview", operation, "denied"],
            ])
        finally:
            self.action("service", "access", original)

    def mark(self, *cases):
        for case in cases:
            self.results[case] = "PASS"

    def start(self):
        args = ["-m", "app.review_service", "--state", str(self.state),
                "--socket", str(self.endpoint), "--socket-gid", str(self.gid)]
        command = self.command("service")
        wrapper = ["sh", "-c", 'printf "%s\\n" "$$"; exec "$@"', "sh", command[-1]]
        self.process = subprocess.Popen(command[:-1] + wrapper + ["-B"] + args, cwd=self.project,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True)
        import select
        readable, _, _ = select.select([self.process.stdout], [], [], 10)
        require(bool(readable))
        self.pid = int(self.process.stdout.readline())
        for _ in range(100):
            if self.process.poll() is not None:
                break
            try:
                self.snapshot = self.as_role(
                    "service", "-m", "verification.lifecycle", "--pid", self.pid,
                    "--state", self.state, "--socket", self.endpoint, "--socket-gid", self.gid,
                )
                require(self.snapshot["result"] == "PASS")
                fd = os.pidfd_open(self.pid)
                try:
                    children = Path(f"/proc/{self.process.pid}/task/{self.process.pid}/children")
                    require(str(self.pid) in children.read_text().split())
                    require(self.snapshot["start_ticks"] == int(
                        Path(f"/proc/{self.pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
                    ))
                except BaseException:
                    os.close(fd)
                    raise
                self.pidfd = fd
                return
            except subprocess.CalledProcessError:
                time.sleep(0.05)
        raise RuntimeError("Listener startup failed")

    def stop(self, sig=signal.SIGTERM):
        if self.process is None:
            return
        if self.process.poll() is None:
            if self.pidfd is None:
                self.process.terminate()
            else:
                signal.pidfd_send_signal(self.pidfd, sig)
        outcome = self.process.wait(timeout=20)
        if self.pidfd is not None:
            os.close(self.pidfd)
            self.pidfd = None
        self.process.stdout.close()
        self.process.stderr.close()
        self.process = self.pid = None
        if sig == signal.SIGTERM:
            require(outcome == 0 and not os.path.lexists(self.endpoint))

    def submit(self, observation="sample"):
        return self.request("submitter", "pending", "submit", asset_id=self.config["asset_id"],
                            observation=observation, reviewer_uid=self.roles["reviewer"]["uid"])["operation_id"]

    def decision(self, op, binding, accepted, expected):
        return self.request("reviewer", expected, "decide", operation_id=op,
                            binding=binding, accepted=accepted)

    def run(self, expiry):
        original = {"reviewers": [self.roles["reviewer"]["uid"]], "submitters": [self.roles["submitter"]["uid"]]}
        ancestors(self.path, {0})
        require(not self.path.is_symlink())
        metadata(self.path, {0})
        tree(self.project, {0})
        tree(self.python.parent.parent, {0})
        # This state is a new fixture. Refuse deployment state and existing sockets.
        require({entry.name for entry in self.state.iterdir()} == {"access.json", "scope.json"})
        require(not os.path.lexists(self.endpoint))
        for name in ("access.json", "scope.json"):
            require(not (self.state / name).is_symlink())
        for role, identity in self.roles.items():
            actual = self.as_role(role, "-c", "import json, os; print(json.dumps([os.geteuid(),os.getegid(),sorted(os.getgroups())]))")
            require(actual == [identity["uid"], identity["gid"], sorted(identity["groups"])])
        self.mark("A1")
        self.current = "A2"
        self.as_role("service", "-m", "verification.isolation", "service", "--fixture", self.path)
        self.mark("A2")
        self.current = "F1"
        self.as_role("service", "-m", "app.review_service", "--initialize", "--state", self.state, parse=False)
        self.start()
        self.mark("F1")
        self.current = "R1"
        operation = self.submit(f"token={MARKER}")
        self.mark("R1")
        self.current = "F2"
        state_check = self.as_role("service", "-m", "verification.isolation", "service", "--fixture", self.path)
        require(state_check["storage"] == "PASS")
        for role in ("reviewer", "submitter", "outsider"):
            self.current = "F2"
            options = ["--fixture", self.path]
            if role != "outsider":
                options += [
                    "--request", canonical({"action": "preview", "operation_id": operation}),
                    "--expect", "pending" if role == "reviewer" else "blocked",
                ]
            self.as_role(role, "-m", "verification.isolation", role, *options)
        self.mark("F2", "F3", "R8")
        self.current = "K1"
        account = self.roles["service"]
        with TemporaryDirectory(prefix="phase08a-k1-") as directory:
            report = Path(directory) / "k1.xml"
            report.touch(mode=0o600)
            os.chown(report, account["uid"], account["gid"])
            Path(directory).chmod(0o711)
            result = subprocess.run(
                self.command("service", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                             f"--junitxml={report}", "-o", "junit_family=xunit2", K1_NODE),
                cwd=self.project, capture_output=True, check=False, timeout=120,
            )
            with report.open("rb") as stream:
                xml = stream.read(1_048_577)
            self.results["K1"] = classify_k1(result.returncode, xml) if len(xml) <= 1_048_576 else "FAIL"
            if self.results["K1"] == "FAIL":
                raise ValueError("K1 did not produce exactly one successful identity test")
        self.current = "I2"
        self.action("service", "integrity", [operation, original["submitters"][0]])
        self.mark("I2")
        self.current = "R2"
        for action, fields in (("preview", {}), ("draft", {}), ("decide", {"binding": "", "accepted": True})):
            self.request("submitter", "blocked", action, operation_id=operation, **fields)
        self.mark("R2")
        self.current = "R5"
        self.request("reviewer", "blocked", "draft", operation_id=operation)
        self.mark("R5")
        self.current = "L1"
        binding = self.request("reviewer", "pending", "preview", operation_id=operation)["binding"]
        before = self.snapshot
        self.stop()
        self.start()
        require((before["pid"], before["start_ticks"]) != (self.snapshot["pid"], self.snapshot["start_ticks"]))
        require(self.request("reviewer", "pending", "preview", operation_id=operation)["binding"] == binding)
        self.mark("L1")
        self.current = "R6"
        # setpriv grants the socket GID to this one child process only; /etc/group is untouched.
        self.second_reviewer(operation, original)
        self.mark("R6")
        self.current = "R7"
        self.request("service", "blocked", "preview", operation_id=operation)
        self.action("service", "access", {"reviewers": original["reviewers"], "submitters": []})
        try:
            self.request("submitter", "blocked", "preview", operation_id=operation)
        finally:
            self.action("service", "access", original)
        self.mark("R7")
        self.current = "R9"
        for frame in ("json", "duplicate", "nonfinite"):
            require(self.action("reviewer", "invalid_frame", frame)["status"] == "blocked")
        self.request("reviewer", "blocked", "preview", operation_id=operation, uid=self.roles["reviewer"]["uid"])
        self.request("submitter", "blocked", "submit", asset_id="excluded-fixture",
                     observation="fixture", reviewer_uid=original["reviewers"][0])
        self.mark("R9")
        self.current = "I1"
        self.request("submitter", "blocked", "submit", asset_id=self.config["asset_id"],
                     observation="x" * 65536, reviewer_uid=original["reviewers"][0])
        require(self.action("reviewer", "invalid_frame", "oversize")["status"] == "blocked")
        self.mark("I1")
        self.current = "R3"
        self.decision(operation, "invalid", True, "blocked")
        self.decision(operation, binding, True, "approved")
        self.request("reviewer", "drafted", "draft", operation_id=operation)
        self.decision(operation, binding, True, "blocked")
        self.mark("R3")
        self.current = "K2"
        required_identity_events = [
            [original["submitters"][0], "submit", operation, "pending"],
            [original["submitters"][0], "preview", operation, "denied"],
            [original["reviewers"][0], "preview", operation, "pending"],
            [original["reviewers"][0], "decide", operation, "approved"],
            [original["reviewers"][0], "draft", operation, "drafted"],
            [self.roles["outsider"]["uid"], "preview", operation, "denied"],
            [self.service_uid, "unknown", None, "unauthorized_peer"],
            [original["submitters"][0], "unknown", None, "unauthorized_peer"],
        ]
        identity_result = self.action("service", "identity_evidence", required_identity_events)
        require(identity_result["matched"] == len(required_identity_events))
        self.mark("K2")
        self.current = "R4"
        rejected = self.submit()
        second = self.request("reviewer", "pending", "preview", operation_id=rejected)
        self.decision(rejected, second["binding"], False, "declined")
        self.request("reviewer", "blocked", "draft", operation_id=rejected)
        self.mark("R4")
        self.current = "L2"
        count = self.action("service", "integrity")["events"]
        self.stop()
        self.start()
        self.request("reviewer", "drafted", "draft", operation_id=operation)
        self.mark("L2")
        self.current = "L4"
        require(self.action("service", "integrity")["events"] == count)
        self.mark("L4")
        self.current = "I4"
        with TemporaryDirectory(prefix="phase08a-integrity-") as directory:
            account = self.roles["service"]
            report = Path(directory) / "integrity.xml"
            report.touch(mode=0o600)
            os.chown(report, account["uid"], account["gid"])
            Path(directory).chmod(0o711)
            self.as_role("service", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                         f"--junitxml={report}", "tests/test_durable_review.py::test_corrupt_ledger_blocks_draft",
                         "tests/test_checkpoint.py", parse=False)
            from xml.etree import ElementTree
            cases = ElementTree.parse(report).findall("./testsuite/testcase")
            require(len(cases) == 16 and all(len(case) == 0 for case in cases))
        self.mark("I4")
        self.current = "L3"
        self.as_role(
            "service", "-m", "verification.lifecycle", "--pid", self.pid,
            "--start-ticks", self.snapshot["start_ticks"], "--state", self.state,
            "--socket", self.endpoint, "--socket-gid", self.gid,
        )
        stale = self.endpoint.lstat()
        self.stop(signal.SIGKILL)
        try:
            try:
                self.start()
            except RuntimeError:
                require(self.process is not None and self.process.wait(timeout=5) == 1)
                require(self.process.stderr.read().strip() == "Review socket path already exists")
                require(os.path.samestat(stale, self.endpoint.lstat()))
            else:
                raise ValueError("Stale socket was replaced")
        finally:
            if self.process is not None and self.process.poll() is not None:
                self.process.stdout.close()
                self.process.stderr.close()
                self.process = self.pid = None
        self.mark("L3")
        # Cleanup is restricted to the inode we observed before terminating
        # the dedicated fixture service. Administrative reuse requires a new run.
        require(os.path.samestat(stale, self.endpoint.lstat()))
        self.endpoint.unlink()
        if expiry:
            self.current = "I3"
            self.start()
            operation = self.submit()
            binding = self.request("reviewer", "pending", "preview", operation_id=operation)["binding"]
            time.sleep(1801)
            self.decision(operation, binding, True, "blocked")
            self.action("service", "expired", [operation, original["reviewers"][0]])
            self.mark("I3")
        self.current = "cleanup"
        self.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=checked_path)
    parser.add_argument("--with-expiry", action="store_true", help="Wait 30 minutes for the real expiry check")
    parser.add_argument(
        "--helper", choices=["request", "invalid_frame", "access", "integrity", "expired", "identity_evidence"]
    )
    parser.add_argument("--state", type=checked_path)
    parser.add_argument("--socket", type=checked_path)
    parser.add_argument("--service-uid", type=int)
    args = parser.parse_args()
    if args.helper:
        if args.helper in ("access", "integrity", "expired", "identity_evidence") and os.geteuid() != args.service_uid:
            parser.error("This operation runs as the fixture service user")
        print(canonical(helper(args.helper, args.state, args.socket, args.service_uid)))
        return 0
    if os.geteuid() != 0 or args.fixture is None:
        parser.error("Run as an authorized administrator with --fixture and existing accounts")
    runner = None
    try:
        runner = Acceptance(args.fixture)
        runner.run(args.with_expiry)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        results = runner.results if runner else dict.fromkeys(MATRIX, "NOT RUN")
        current = runner.current if runner else None
        if current in results:
            results[current] = "FAIL"
        report = {"result": "FAIL", "case": current, "category": type(error).__name__, "cases": results}
        if isinstance(error, subprocess.CalledProcessError):
            report["detail"] = subprocess_detail(error)
            if isinstance(error.__context__, subprocess.CalledProcessError):
                report["prior_detail"] = subprocess_detail(error.__context__)
        print(canonical(report))
        return 1
    finally:
        if runner is not None and runner.process is not None:
            try:
                runner.stop()
            except (OSError, ValueError, subprocess.SubprocessError):
                print("Fixture shutdown requires administrator verification", file=sys.stderr)
    outcomes = set(runner.results.values())
    status = "BLOCKED" if "BLOCKED" in outcomes else "PASS" if outcomes == {"PASS"} else "NOT RUN"
    print(canonical({"result": status, "cases": runner.results}))
    return 0 if status == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
