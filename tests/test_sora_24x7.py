import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

import pytest

from app.conversation.auth import OwnerAuth, auth_path, initialize
from app.conversation.server import Limits
from app.conversation.store import Store
from deploy.sora import ops
from test_vps_deployment import APPLICATION_FIXTURE, ROOT, TEMPLATES, service_environment


PASSWORD = "synthetic recovery passphrase only"


class Notifications:
    def __init__(self):
        self.events = []

    def send(self, payload):
        self.events.append(payload)


def settings(tmp_path):
    config = ops.parse_config(TEMPLATES / "operations.toml.example")
    for name in ("data", "archives", "restores", "ops", "run"):
        (tmp_path / name).mkdir(mode=0o700)
    config["service"].update(database=str(tmp_path / "data" / "chat.sqlite3"),
                             socket=str(tmp_path / "run" / "origin" / "proxy.sock"))
    config["backup"].update(archive_root=str(tmp_path / "archives"),
                            restore_root=str(tmp_path / "restores"), minimum_free_mib=1)
    return config, tmp_path / "ops"


def test_monitor_thresholds_and_redacted_alerts(tmp_path, monkeypatch):
    config, root = settings(tmp_path)
    secret = "synthetic-sensitive-provider-credential"
    now = 200000

    class Manager:
        def show(self, unit):
            return {"ActiveState": "active", "CPUUsageNSec": "61000000000",
                    "MemoryCurrent": str(1500 * ops.MIB), "MainPID": "420",
                    "NRestarts": "2"}

    def probe(_path, _origin, route):
        if route == "ready":
            return 503, {"reason": "storage_unavailable", "extra": secret}
        if route == "operations":
            return 200, {"uptime_seconds": 60, "active_streams": 3, "active_workers": 2,
                         "active_connections": 9, "owner_state": "unavailable",
                         "provider_state": "ERROR", "private": secret}
        return 200, {}

    disk = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda _: disk._replace(free=256 * ops.MIB))
    report = ops.collect(config, {"epoch": now - 60, "cpu_ns": 1000000000, "pid": 420},
                         Manager(), {"backup_failed": True, "restore_failed": True,
                                     "verification_failed": True}, now=now, get_probe=probe)
    assert report["cpu_percent"] == 100
    assert report["active_streams"] == 3
    assert report["database_access"] == "unavailable"
    assert report["alerts"] == {
        "not_ready": "critical", "database_unavailable": "critical", "auth_unavailable": "critical",
        "provider_error": "warning", "cpu_high": "critical", "memory_high": "critical",
        "disk_low": "critical", "repeated_restarts": "warning", "backup_overdue": "warning",
        "verification_overdue": "warning", "backup_failed": "critical", "restore_failed": "critical",
        "verification_failed": "critical",
    }
    assert secret not in json.dumps(report)
    sink = Notifications()
    monkeypatch.setattr(ops, "collect", lambda *_: report)
    ops.monitor(config, root, Manager(), sink)
    ops.monitor(config, root, Manager(), sink)
    assert len(sink.events) == len(report["alerts"])
    assert all(set(event) == {"event", "severity", "epoch"} for event in sink.events)
    assert secret not in json.dumps(sink.events)
    with pytest.raises(ValueError):
        ops.notify(sink, secret, "critical")


def test_unconfigured_provider_warns_without_marking_local_service_unready(tmp_path):
    config, _ = settings(tmp_path)

    class Manager:
        def show(self, unit):
            return {"ActiveState": "active"}

    def probe(_path, _origin, route):
        if route == "operations":
            return 200, {"owner_state": "available", "provider_state": "NOT CONFIGURED"}
        return 200, {"status": "ready" if route == "ready" else "ok"}

    report = ops.collect(config, {}, Manager(), {}, get_probe=probe)
    assert report["readiness"] is True
    assert report["database_access"] == "available"
    assert report["provider_state"] == "NOT CONFIGURED"
    assert report["alerts"]["provider_error"] == "warning"
    assert "not_ready" not in report["alerts"]


def test_optional_notification_adapters_receive_same_safe_event():
    email, webhook, telegram, local = (Notifications() for _ in range(4))
    ops.notify(ops.Fanout(email, webhook, telegram, local), "backup_failed", "critical")
    assert email.events == webhook.events == telegram.events == local.events
    assert set(email.events[0]) == {"event", "severity", "epoch"}


def test_rotation_and_resource_limits(tmp_path, monkeypatch):
    path = tmp_path / "diagnostics.jsonl"
    for index in range(100):
        ops.append_diagnostics(path, {"epoch": index}, max_bytes=128, generations=2)
    assert len(list(tmp_path.iterdir())) == 3
    assert all(file.stat().st_size <= 128 for file in tmp_path.iterdir())
    assert json.loads(path.read_text().splitlines()[-1]) == {"epoch": 99}
    monkeypatch.setenv("SORA_MAX_CONNECTIONS", "20")
    monkeypatch.setenv("SORA_MAX_REQUESTS", "7")
    monkeypatch.setenv("SORA_MAX_STREAMS", "5")
    monkeypatch.setenv("SORA_MAX_WORKERS", "2")
    monkeypatch.setenv("SORA_REQUEST_SECONDS", "4")
    assert Limits.load() == Limits(20, 7, 5, 2, 4, 195)
    monkeypatch.setenv("SORA_MAX_CONNECTIONS", "19")
    with pytest.raises(ValueError, match="reserved"):
        Limits.load()


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="systemd-analyze unavailable")
def test_units_and_opt_in_timer(tmp_path):
    names = ("sora.service", "sora-proxy.service", "sora-ops@.service", "sora-monitor.timer",
             "sora-backup.timer", "sora-backup-verify.timer")
    for name in names:
        text = (TEMPLATES / name).read_text()
        text = text.replace("/opt/sora/current/.venv/bin/python", sys.executable)
        text = text.replace("/usr/sbin/nginx", shutil.which("nginx") or "/bin/true")
        (tmp_path / name).write_text(text)
    result = subprocess.run(["systemd-analyze", "verify", *names], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert not result.stderr, result.stderr
    assert "RestartSteps=3" in (tmp_path / "sora.service").read_text()
    assert "ExecStartPost=" in (tmp_path / "sora.service").read_text()
    assert "Persistent=false" in (tmp_path / "sora-backup.timer").read_text()


class ProcessManager:
    def __init__(self, config, app_file):
        self.config = config
        self.service = config["service"]
        self.app_file = app_file
        self.processes = {}
        self.result = {}
        self.history = []

    def show(self, unit):
        process = self.processes.get(unit)
        active = process is not None and process.poll() is None
        return {"ActiveState": "active" if active else "inactive",
                "MainPID": str(process.pid if active else 0),
                "Result": self.result.get(unit, "success")}

    def start(self, unit):
        self.history.append(("start", unit))
        if self.show(unit)["ActiveState"] == "active":
            return
        if unit == ops.APP:
            env = service_environment(self.service["database"], self.service["socket"], self.service["origin"])
            env["PYTHONPATH"] = str(ROOT)
            command = [sys.executable, str(self.app_file)]
        else:
            env = os.environ.copy()
            command = [sys.executable, "-c", "import time; time.sleep(120)"]
        self.processes[unit] = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL,
                                                 stderr=subprocess.DEVNULL)
        self.result[unit] = "success"

    def stop(self, unit):
        self.history.append(("stop", unit))
        process = self.processes[unit]
        if process.poll() is None:
            process.terminate()
        code = process.wait(timeout=10)
        if unit == ops.APP and code != 0:
            self.result[unit] = "exit-code"

    def close(self):
        for process in self.processes.values():
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def exec_backup(config, command, *paths):
    # Exercise the production unprivileged worker as the local test user.
    return json.loads(ops.run(sys.executable, "-m", "deploy.sora.ops",
                              "_" + command, *map(str, paths), timeout=12))


def local_http(config, path, body=None, session=None):
    service = config["service"]
    headers = {"X-SORA-Local-Metrics": "1"} if path == "operations" else {}
    if body is not None:
        headers.update({"Origin": service["origin"], "Content-Type": "application/json",
                        "X-MY-Agent": "1"})
    if session:
        headers["Cookie"] = "__Host-sora_session=" + session
    client = ops.UnixHTTP(service["socket"], service["origin"].removeprefix("https://"))
    try:
        client.request("GET" if body is None else "POST", "/api/v1/" + path,
                       None if body is None else json.dumps(body), headers)
        response = client.getresponse()
        return response.status, json.loads(response.read())
    finally:
        client.close()


def check_history_poll(status, result):
    # Keep the failing HTTP layer visible without printing history or session
    # data. A failed poll must not be retried as a pending assistant turn.
    if status != 200 or not isinstance(result, dict) or not isinstance(result.get("messages"), list):
        reason = result.get("error") if isinstance(result, dict) else None
        if reason not in ("storage_unavailable", "service_error", "http_capacity",
                          "unknown_conversation", "authentication_required", "invalid_origin"):
            reason = "unexpected_response"
        pytest.fail(f"Conversation history GET failed (HTTP {status}, {reason})", pytrace=False)


@pytest.mark.parametrize("status,body,reason", [
    (503, {"error": "storage_unavailable"}, "storage_unavailable"),
    (401, {"error": "authentication_required"}, "authentication_required"),
    (200, {"messages": "private fixture text"}, "unexpected_response"),
    (500, {"error": "private fixture text"}, "unexpected_response"),
])
def test_history_poll_diagnosis(status, body, reason):
    with pytest.raises(pytest.fail.Exception) as failure:
        check_history_poll(status, body)
    assert str(failure.value) == f"Conversation history GET failed (HTTP {status}, {reason})"


@pytest.mark.skipif(os.getuid() == 0, reason="Backup worker must run as a non-root user")
def test_process_quiescence_backup_restore_and_crash_recovery(tmp_path):
    config, root = settings(tmp_path)
    services = config["service"]
    db = Path(services["database"])
    initialize(auth_path(db), PASSWORD)
    app_file = tmp_path / "start.py"
    app_file.write_text(APPLICATION_FIXTURE)
    manager, sink = ProcessManager(config, app_file), Notifications()

    def ready():
        ops.startup(services["socket"], services["origin"], seconds=4)

    def turn(cid, text):
        status, result = local_http(config, f"conversations/{cid}/messages",
                                    {"text": text, "request_id": str(uuid.uuid4())}, token)
        assert status == 202
        return result["id"]

    def wait_state(mid, expected):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            status, result = local_http(config, f"conversations/{cid}", session=token)
            check_history_poll(status, result)
            if any(row["id"] == mid and expected(row) for row in result["messages"]):
                return
            time.sleep(.025)
        pytest.fail("Synthetic turn failed to reach expected state")

    try:
        manager.start(ops.APP)
        ready()
        manager.start(ops.PROXY)
        token = OwnerAuth(auth_path(db)).login(PASSWORD)
        cid = local_http(config, "conversations", {}, token)[1]["id"]
        saved = turn(cid, "completed")
        wait_state(saved, lambda row: row["state"] == "completed")
        pending = turn(cid, "interrupt this turn")
        wait_state(pending, lambda row: bool(row["text"]))
        _, metrics = local_http(config, "operations")
        assert metrics["active_workers"] == 1
        assert "model" not in metrics

        def quiesced(config, action, *paths):
            assert all(manager.show(unit)["ActiveState"] == "inactive" for unit in (ops.APP, ops.PROXY))
            return exec_backup(config, action, *paths)

        manager.history.clear()
        started = time.perf_counter()
        ops.maintenance(config, root, "backup", manager, sink, dispatch=quiesced, check_ready=ready)
        backup_seconds = time.perf_counter() - started
        assert manager.history == [("stop", ops.PROXY), ("stop", ops.APP),
                                   ("start", ops.APP), ("start", ops.PROXY)]
        assert sink.events[-1]["event"] == "backup_verified"
        wait_state(pending, lambda row: row["state"] == "interrupted" and row["error"] == "server_shutdown")
        status = ops.read_state(root / "backup.json")
        assert status["verification_failed"] is False

        # An independent SQLite writer prevents a second archive. Its lock is
        # released before the orchestrator verifies restarted readiness.
        def busy(config, action, *paths):
            with sqlite3.connect(auth_path(db)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                return quiesced(config, action, *paths)

        with pytest.raises(subprocess.SubprocessError):
            ops.maintenance(config, root, "backup", manager, sink, dispatch=busy, check_ready=ready)
        assert sink.events[-1]["event"] == "backup_failed"
        assert ops.read_state(root / "backup.json")["archive"] == status["archive"]
        assert manager.show(ops.APP)["ActiveState"] == "active"

        later = turn(cid, "saved after the backup point")
        wait_state(later, lambda row: row["state"] == "completed")
        killed = turn(cid, "interrupt this turn")
        wait_state(killed, lambda row: bool(row["text"]))
        archive = Path(config["backup"]["archive_root"]) / status["archive"]
        snapshot = json.loads((archive / "manifest.json").read_text())
        snapshot_age = time.time() - datetime.fromisoformat(snapshot["created_utc"]).timestamp()
        original = manager.processes[ops.APP]
        original.send_signal(signal.SIGKILL)
        original.wait(timeout=5)
        started = time.perf_counter()
        manager.start(ops.APP)
        ready()
        restart_seconds = time.perf_counter() - started
        wait_state(killed, lambda row: row["error"] == "server_restart" and row["text"] == "fixture-prefix")
        wait_state(later, lambda row: row["state"] == "completed")

        def fail(*_args):
            raise OSError("synthetic-private-restoration-error")

        with pytest.raises(OSError):
            ops.maintenance(config, root, "restore", manager, sink, dispatch=fail)
        assert sink.events[-1]["event"] == "restore_failed"
        assert "synthetic-private" not in json.dumps(sink.events)
        started = time.perf_counter()
        ops.maintenance(config, root, "restore", manager, sink, dispatch=exec_backup)
        restore_seconds = time.perf_counter() - started
        restored = Path(config["backup"]["restore_root"]) / ops.read_state(root / "backup.json")["restore"]
        copied = restored / "conversations.sqlite3"
        assert not OwnerAuth(auth_path(copied)).valid(token)
        assert OwnerAuth(auth_path(copied)).login(PASSWORD)
        records = Store(copied).chat(cid)["messages"]
        assert saved in {row["id"] for row in records}
        assert later not in {row["id"] for row in records}
        print(json.dumps({"backup_and_restart_seconds": round(backup_seconds, 3),
                          "crash_restart_readiness_seconds": round(restart_seconds, 3),
                          "restore_verify_seconds": round(restore_seconds, 3),
                          "snapshot_age_at_crash_seconds": round(snapshot_age, 3),
                          "completed_turns_after_backup_excluded": 1}))
    finally:
        manager.close()


def test_backup_capacity_rejects_before_stop(tmp_path):
    config, root = settings(tmp_path)
    config["backup"]["maximum_mib"] = 1
    db = Path(config["service"]["database"])
    Store(db)
    initialize(auth_path(db), PASSWORD)
    sink = Notifications()
    with pytest.raises(ops.OpsError, match="backup_capacity"):
        ops.maintenance(config, root, "backup", None, sink)
    assert sink.events[-1]["event"] == "backup_failed"


@pytest.mark.parametrize("fault", ["low_volume", "retained_copies", "interrupted_staging", "unsafe_entry", "inventory_limit"])
def test_restore_capacity_failure_keeps_prior_restore_and_never_dispatches(tmp_path, monkeypatch, fault):
    config, root = settings(tmp_path)
    cfg = config["backup"]
    cfg["restore_maximum_mib"] = 5
    archives = Path(cfg["archive_root"])
    restores = Path(cfg["restore_root"])
    archive = archives / "backup-20260101T000000Z-abcdefgh"
    archive.mkdir()
    for name in ("conversations.sqlite3", "owner.sqlite3"):
        # Use lengths only: the existing private worker still verifies the actual archive.
        (archive / name).touch()
        with (archive / name).open("r+b") as stream:
            stream.truncate(ops.MIB // 2)
    prior = restores / "restore-20260101T000000Z-abcdefgh"
    prior.mkdir()
    (prior / "conversations.sqlite3").write_bytes(b"synthetic prior copy")
    ops.save_state(root / "backup.json", {"archive": archive.name, "restore": prior.name})
    disk = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda path: disk._replace(free=(
        3 * ops.MIB if path == restores and fault == "low_volume" else 20 * ops.MIB)))
    if fault == "retained_copies":
        owner = auth_path(prior / "conversations.sqlite3")
        owner.parent.mkdir()
        with owner.open("wb") as stream:
            stream.truncate(3 * ops.MIB)
    if fault == "interrupted_staging":
        staged = restores / ".sora-staging-abcd"
        staged.mkdir()
        (staged / "conversations.sqlite3-journal").write_bytes(b"x" * (3 * ops.MIB))
    if fault == "unsafe_entry":
        (prior / "link").symlink_to(archives, target_is_directory=True)
    if fault == "inventory_limit":
        monkeypatch.setattr(ops, "INVENTORY_LIMIT", 1)
    before = sorted(path.relative_to(restores) for path in restores.rglob("*"))
    sink = Notifications()
    dispatched = []

    def dispatch(*args):
        dispatched.append(args)

    reason = {"unsafe_entry": "unexpected_restore_entry",
              "inventory_limit": "restore_inventory_limit"}.get(fault, "restore_capacity")
    with pytest.raises(ops.OpsError, match=reason):
        ops.maintenance(config, root, "restore", None, sink, dispatch=dispatch)
    assert not dispatched
    assert sorted(path.relative_to(restores) for path in restores.rglob("*")) == before
    assert (prior / "conversations.sqlite3").read_bytes() == b"synthetic prior copy"
    state = ops.read_state(root / "backup.json")
    assert (state["archive"], state["restore"], state["restore_failed"]) == (archive.name, prior.name, True)
    assert [report["event"] for report in sink.events] == ["restore_failed"]

    # After space is available (or the owner has removed the unsafe entry),
    # the same archive may be restored by an explicit new request.
    if fault == "unsafe_entry":
        (prior / "link").unlink()
    monkeypatch.setattr(ops, "INVENTORY_LIMIT", 10_000)
    cfg["restore_maximum_mib"] = 20
    monkeypatch.setattr(ops.shutil, "disk_usage", lambda _: disk._replace(free=20 * ops.MIB))
    ops.maintenance(config, root, "restore", None, sink, dispatch=dispatch)
    assert len(dispatched) == 1
    assert dispatched[0][1:3] == ("restore", archive)
    assert dispatched[0][3].parent == restores
    assert dispatched[0][3] != prior
    assert ops.read_state(root / "backup.json")["restore_failed"] is False


@pytest.mark.parametrize("probe_fault", [False, True])
def test_monitor_covers_restore_volume_without_masking_local_readiness(tmp_path, monkeypatch, probe_fault):
    config, _ = settings(tmp_path)
    restores = Path(config["backup"]["restore_root"])
    disk = shutil.disk_usage(tmp_path)

    def disk_usage(path):
        if path == restores and probe_fault:
            raise PermissionError("synthetic-private-volume-detail")
        return disk._replace(free=(100 if path == restores else 20_000) * ops.MIB)

    class Manager:
        def show(self, _unit):
            return {"ActiveState": "active"}

    monkeypatch.setattr(ops.shutil, "disk_usage", disk_usage)
    report = ops.collect(config, {}, Manager(), {}, get_probe=lambda *_: (200, {}))
    assert report["readiness"] is True
    assert "synthetic-private-volume-detail" not in json.dumps(report)
    if probe_fault:
        assert report["alerts"]["disk_probe_failed"] == "warning"
        assert report["disk_free_mib"] is None
    else:
        assert report["alerts"]["disk_low"] == "critical"
        assert report["disk_free_mib"] == 100


def test_restore_capacity_config_accepts_legacy_but_rejects_invalid_limit(tmp_path):
    config = tmp_path / "operations.toml"
    example = (TEMPLATES / "operations.toml.example").read_text()
    config.write_text(example.replace("restore_maximum_mib = 8192\n", ""))
    backup = ops.parse_config(config)["backup"]
    assert backup["restore_maximum_mib"] == backup["maximum_mib"]
    config.write_text(example.replace("restore_maximum_mib = 8192", "restore_maximum_mib = 0"))
    with pytest.raises(ValueError, match="Invalid operations threshold"):
        ops.parse_config(config)
