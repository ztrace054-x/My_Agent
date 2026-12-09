"""Private systemd probes, notifications and quiesced maintenance."""
import argparse
import fcntl
import http.client
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

APP, PROXY = "sora.service", "sora-proxy.service"
MIB = 1024**2
INVENTORY_LIMIT = 10_000
ARCHIVE = re.compile(r"backup-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{8}")
OPS_STATE = Path("/var/lib/sora-ops")
EVENTS = {
    "unavailable", "not_ready", "database_unavailable", "auth_unavailable",
    "provider_error", "repeated_restarts", "cpu_high", "memory_high", "disk_low",
    "backup_failed", "backup_overdue", "verification_failed", "verification_overdue",
    "restore_failed", "service_recovery_failed", "backup_verified", "restore_verified",
    "monitor_failed", "retention_review", "disk_probe_failed",
}


class OpsError(Exception):
    pass


class Notifier(Protocol):
    def send(self, payload: dict) -> None: ...


class Journal:
    def send(self, payload):
        print(json.dumps(payload, separators=(",", ":")), flush=True)


class Fanout:
    """Dispatch the sanitized payload to configured notification adapters."""
    def __init__(self, *sinks: Notifier):
        self.sinks = sinks

    def send(self, payload):
        for sink in self.sinks:
            try:
                sink.send(payload.copy())
            except Exception:
                # An adapter may include credentials in its error. Keep detail local
                # to that adapter and continue delivering to the other sinks.
                Journal().send({"event": "notification_delivery_failed",
                                "severity": "warning", "epoch": int(time.time())})


def notify(sink, event, severity):
    if event not in EVENTS or severity not in ("info", "warning", "critical"):
        raise ValueError("Unknown notification event")
    # All values are controlled event vocabulary. No exception text, paths,
    # configuration values, HTTP payloads, or local artifact data crosses this boundary.
    sink.send({"event": event, "severity": severity, "epoch": int(time.time())})


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, host):
        super().__init__(host, timeout=1)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def probe(path, origin, route):
    with closing(UnixHTTP(str(path), urlsplit(origin).netloc)) as client:
        headers = {"X-SORA-Local-Metrics": "1"} if route == "operations" else {}
        client.request("GET", "/api/v1/" + route, headers=headers)
        response = client.getresponse()
        data = response.read(4097)
        if len(data) > 4096:
            raise ValueError("Oversized probe response")
        payload = json.loads(data)
        if not isinstance(payload, dict):
            raise ValueError("Invalid probe response")
        return response.status, payload


def startup(path, origin, seconds=18):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            status, payload = probe(path, origin, "health")
            if status == 200 and payload.get("status") == "ok":
                status, payload = probe(path, origin, "ready")
                if status == 200 and payload.get("status") == "ready":
                    return
        except (OSError, http.client.HTTPException, ValueError):
            pass
        time.sleep(.2)
    raise OpsError("startup_readiness_failed")


def read_state(path):
    try:
        with path.open("rb") as source:
            data = json.loads(source.read(16385))
        if not isinstance(data, dict):
            raise OpsError("invalid_operational_state")
        return data
    except FileNotFoundError:
        return {}


def save_state(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stage:
        staged = Path(stage.name)
        try:
            json.dump(value, stage, separators=(",", ":"))
            stage.flush()
            os.fsync(stage.fileno())
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def operation_lock(root):
    fd = os.open(root / "maintenance.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(fd, "rb+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def run(*args, timeout=45):
    return subprocess.run(args, text=True, capture_output=True, check=True, timeout=timeout).stdout


class Systemd:
    def show(self, unit):
        properties = "ActiveState,Result,MainPID,NRestarts,CPUUsageNSec,MemoryCurrent"
        return dict(line.split("=", 1) for line in
                    run("systemctl", "show", unit, "-p", properties).splitlines() if "=" in line)

    def stop(self, unit):
        run("systemctl", "stop", unit)

    def start(self, unit):
        run("systemctl", "start", unit)


def worker(config, action, *paths):
    return json.loads(run("/usr/bin/setpriv", "--reuid=sora", "--regid=sora", "--clear-groups", sys.executable,
                          "-m", "deploy.sora.ops", "_" + action, *map(str, paths),
                          timeout=config["backup"]["worker_timeout_seconds"]))


def cycle_backup(manager, create, check_ready):
    """Only the healthy service pair enters automatic maintenance."""
    if any(manager.show(unit).get("ActiveState") != "active" for unit in (APP, PROXY)):
        raise OpsError("services_not_active")
    try:
        for unit in (PROXY, APP):
            manager.stop(unit)
        for unit in (PROXY, APP):
            state = manager.show(unit)
            if (state.get("ActiveState"), state.get("MainPID"), state.get("Result")) != ("inactive", "0", "success"):
                raise OpsError("quiescence_not_verified")
        return create()
    finally:
        try:
            manager.start(APP)
            check_ready()
            manager.start(PROXY)
        except (OpsError, OSError, subprocess.SubprocessError):
            raise OpsError("service_recovery_failed") from None


def verified_archive(root, name):
    if not isinstance(name, str) or not ARCHIVE.fullmatch(name):
        raise OpsError("no_verified_backup")
    return root / name


def prepare_backup(config):
    from app.conversation.auth import auth_path
    settings = config["backup"]
    root, db = Path(settings["archive_root"]), Path(config["service"]["database"])
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = "backup-" + stamp + "-" + os.urandom(4).hex()
    used = 0
    old = 0
    for index, entry in enumerate(root.iterdir()):
        if index >= INVENTORY_LIMIT:
            raise OpsError("backup_inventory_limit")
        if entry.name.startswith(("backup-", ".sora-staging-")):
            if entry.is_symlink() or not entry.is_dir():
                raise OpsError("unexpected_backup_entry")
            for child in ("manifest.json", "conversations.sqlite3", "owner.sqlite3"):
                file = entry / child
                if file.exists():
                    used += file.stat().st_size
            if time.time() - entry.stat().st_mtime > settings["retention_days"] * 86400:
                old += 1
    estimated = MIB
    for source in (db, auth_path(db)):
        estimated += source.stat().st_size
        for suffix in ("-wal", "-journal"):
            sidecar = Path(str(source) + suffix)
            try:
                estimated += sidecar.stat().st_size
            except FileNotFoundError:
                pass
    if (used + estimated > settings["maximum_mib"] * MIB
            or shutil.disk_usage(root).free - estimated < settings["minimum_free_mib"] * MIB):
        raise OpsError("backup_capacity")
    return root / name, old


def prepare_restore(settings, archive):
    from app.conversation.backup import AUTH, CHAT, STAGING

    root = Path(settings["restore_root"])

    @contextmanager
    def open_directory(path, *, parent=None):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            yield fd
        finally:
            os.close(fd)

    source_bytes = 0
    with open_directory(archive) as source:
        for name in (CHAT, AUTH):
            info = os.stat(name, dir_fd=source, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise OpsError("unexpected_restore_entry")
            source_bytes += info.st_size

    # Count published copies and any abandoned staging files (including journals).
    # Never traverse symlinks, and bound the inventory independently of storage.
    entries = 0

    def inventory(directory, depth):
        nonlocal entries
        used = 0
        with os.scandir(directory) as children:
            for child in children:
                entries += 1
                if entries > INVENTORY_LIMIT:
                    raise OpsError("restore_inventory_limit")
                if depth == 0 and not child.name.startswith(("restore-", STAGING)):
                    continue
                info = child.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode) and depth < 2:
                    with open_directory(child.name, parent=directory) as nested:
                        used += inventory(nested, depth + 1)
                elif depth > 0 and stat.S_ISREG(info.st_mode):
                    used += info.st_size
                else:
                    raise OpsError("unexpected_restore_entry")
        return used

    with open_directory(root) as destination:
        used = inventory(destination, 0)
    # Allow a database-sized rollback journal plus fixed overhead for metadata.
    # This is admission headroom, not a filesystem quota or a migration bound.
    estimated = 2 * source_bytes + MIB
    maximum = settings.get("restore_maximum_mib", settings["maximum_mib"]) * MIB
    if (used + estimated > maximum
            or shutil.disk_usage(root).free - estimated < settings["minimum_free_mib"] * MIB):
        raise OpsError("restore_capacity")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return root / ("restore-" + stamp + "-" + os.urandom(4).hex())


def parse_config(path):
    with path.open("rb") as source:
        config = tomllib.load(source)
    service, backup, monitoring = (config[name] for name in ("service", "backup", "monitor"))
    for key in ("database", "socket"):
        if not Path(service[key]).is_absolute():
            raise ValueError("Absolute service path required")
    for key in ("archive_root", "restore_root"):
        if not Path(backup[key]).is_absolute():
            raise ValueError("Absolute backup path required")
    origin = urlsplit(service["origin"])
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or service["origin"] != "https://" + origin.netloc):
        raise ValueError("Invalid private origin")
    backup.setdefault("restore_maximum_mib", backup["maximum_mib"])
    for table, names in ((backup, ("maximum_mib", "restore_maximum_mib", "minimum_free_mib",
                                  "retention_days", "worker_timeout_seconds", "max_age_hours",
                                  "verification_max_age_hours")),
                         (monitoring, ("cpu_warning", "cpu_critical", "memory_warning_mib",
                                       "memory_critical_mib", "disk_warning_mib", "disk_critical_mib",
                                       "restart_warning", "diagnostic_max_kib", "diagnostic_generations"))):
        if any(type(table[name]) is not int or table[name] <= 0 for name in names):
            raise ValueError("Invalid operations threshold")
    if not (monitoring["cpu_warning"] < monitoring["cpu_critical"]
            and monitoring["memory_warning_mib"] < monitoring["memory_critical_mib"]
            and monitoring["disk_critical_mib"] < monitoring["disk_warning_mib"]
            and 4 <= monitoring["diagnostic_max_kib"] <= 16384
            and 1 <= monitoring["diagnostic_generations"] <= 16
            and backup["worker_timeout_seconds"] <= 3600):
        raise ValueError("Inconsistent thresholds")
    return config


def collect(config, previous, manager, state, *, now=None, get_probe=probe):
    now = int(time.time()) if now is None else now
    service, backup, limits = (config[name] for name in ("service", "backup", "monitor"))
    statuses, alerts = {}, {}
    for route in ("health", "ready", "operations"):
        try:
            statuses[route] = get_probe(service["socket"], service["origin"], route)
        except (OSError, http.client.HTTPException, ValueError):
            statuses[route] = (0, {})
    live, (ready, readiness), (status, metrics) = (statuses[name] for name in ("health", "ready", "operations"))
    if live[0] != 200:
        alerts["unavailable"] = "critical"
    elif ready != 200:
        alerts["not_ready"] = "critical"
    reason = readiness.get("reason")
    if reason in ("storage_unavailable", "storage_recovery"):
        alerts["database_unavailable"] = "critical"
    if reason == "owner_unavailable" or metrics.get("owner_state") == "unavailable":
        alerts["auth_unavailable"] = "critical"
    if reason == "provider_unavailable" or metrics.get("provider_state") in ("ERROR", "NOT CONFIGURED"):
        alerts["provider_error"] = "warning"

    def natural(value):
        return value if type(value) is int and 0 <= value < 2**63 else None

    def number(key, values):
        value = values.get(key)
        return natural(int(value)) if value and value.isdecimal() and len(value) <= 20 else None

    def high(name, value, warning, critical):
        if value is not None and value >= warning:
            alerts[name] = "critical" if value >= critical else "warning"

    app = manager.show(APP)
    proxy = manager.show(PROXY)
    if any(unit.get("ActiveState") != "active" for unit in (app, proxy)):
        alerts["unavailable"] = "critical"
    cpu_total, memory, pid = (number(key, app) for key in ("CPUUsageNSec", "MemoryCurrent", "MainPID"))
    elapsed = now - previous.get("epoch", now)
    old_cpu = natural(previous.get("cpu_ns"))
    cpu = None
    if elapsed > 0 and pid and pid == previous.get("pid") and cpu_total is not None and old_cpu is not None:
        cpu = round(max(0, cpu_total - old_cpu) / elapsed / 10_000_000, 1)
    high("cpu_high", cpu, limits["cpu_warning"], limits["cpu_critical"])
    high("memory_high", memory / MIB if memory is not None else None,
         limits["memory_warning_mib"], limits["memory_critical_mib"])
    restarts = sum(number("NRestarts", unit) or 0 for unit in (app, proxy))
    if restarts >= limits["restart_warning"]:
        alerts["repeated_restarts"] = "warning"
    volumes = (Path(service["database"]).parent, Path(backup["archive_root"]), Path(backup["restore_root"]))
    samples = []
    for path in dict.fromkeys(volumes):
        try:
            samples.append(shutil.disk_usage(path).free // MIB)
        except OSError:
            alerts["disk_probe_failed"] = "warning"
    lowest = min(samples, default=None)
    if lowest is not None and lowest <= limits["disk_warning_mib"]:
        alerts["disk_low"] = "critical" if lowest <= limits["disk_critical_mib"] else "warning"
    free = lowest if "disk_probe_failed" not in alerts else None
    for event, key, maximum in (("backup_overdue", "backup_epoch", "max_age_hours"),
                                ("verification_overdue", "verified_epoch", "verification_max_age_hours")):
        stamp = natural(state.get(key))
        if stamp is None or not 0 <= now - stamp <= backup[maximum] * 3600:
            alerts[event] = "warning"
    for key in ("backup", "verification", "restore"):
        if state.get(key + "_failed") is True:
            alerts[key + "_failed"] = "critical"
    if state.get("service_recovery_failed") is True:
        alerts["service_recovery_failed"] = "critical"
    retention = natural(state.get("retention_candidates"))
    if retention:
        alerts["retention_review"] = "warning"
    provider = metrics.get("provider_state")
    if provider not in ("CONNECTED", "DISCONNECTED", "DEMO / MOCK", "NOT CONFIGURED", "ERROR"):
        provider = "unknown"
    return {"epoch": now, "liveness": live[0] == 200, "readiness": ready == 200,
            "cpu_ns": cpu_total, "cpu_percent": cpu, "pid": pid, "memory_bytes": memory,
            "disk_free_mib": free, "restarts": restarts,
            "provider_state": provider,
            "database_access": ("unavailable" if reason in ("storage_unavailable", "storage_recovery")
                                else "available" if ready == 200 else "unknown"),
            "retention_candidates": retention,
            "backup_epoch": natural(state.get("backup_epoch")),
            "verified_epoch": natural(state.get("verified_epoch")),
            "backup_ok": state.get("backup_failed") is False,
            "verification_ok": state.get("verification_failed") is False,
            **{name: natural(metrics.get(name)) if status == 200 else None for name in
               ("uptime_seconds", "active_connections", "active_streams", "active_workers")},
            "alerts": alerts}


def append_diagnostics(path, report, *, max_bytes, generations):
    import logging
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=generations, encoding="utf-8")
    try:
        handler.emit(logging.LogRecord("sora.monitor", logging.INFO, "", 0,
                                      json.dumps(report, separators=(",", ":")), (), None))
    finally:
        handler.close()


def monitor(config, root, manager, sink):
    path = root / "monitor.json"
    previous = read_state(path)
    report = collect(config, previous, manager, read_state(root / "backup.json"))
    for name, severity in report["alerts"].items():
        if previous.get("alerts", {}).get(name) != severity:
            notify(sink, name, severity)
    limits = config["monitor"]
    append_diagnostics(root / "diagnostics.jsonl", report,
                       max_bytes=limits["diagnostic_max_kib"] * 1024,
                       generations=limits["diagnostic_generations"])
    save_state(path, report)


def maintenance(config, root, action, manager, sink, *, dispatch=worker, check_ready=None):
    with operation_lock(root):
        status_file = root / "backup.json"
        state = read_state(status_file)
        cfg = config["backup"]
        service = config["service"]
        stage = "backup" if action == "backup" else "verification" if action == "verify" else "restore"
        saved = False

        def snapshot():
            nonlocal saved
            destination, old = prepare_backup(config)
            dispatch(config, "create", service["database"], destination)
            verification = dispatch(config, "verify", destination)
            epoch = int(time.time())
            cutoff = verification.get("cutoff_epoch")
            if type(cutoff) is not int or not 0 < cutoff <= epoch:
                raise OpsError("invalid_backup_metadata")
            state.update(archive=destination.name, backup_epoch=cutoff, verified_epoch=epoch,
                         backup_failed=False, verification_failed=False, retention_candidates=old)
            save_state(status_file, state)
            saved = True

        try:
            if action == "backup":
                # Check capacity before imposing downtime. Recheck after quiescing
                # because archive usage and the SQLite files may have changed.
                prepare_backup(config)
                if check_ready is None:
                    def check_ready():
                        startup(service["socket"], service["origin"])
                cycle_backup(manager, snapshot, check_ready)
                state["service_recovery_failed"] = False
                notify(sink, "backup_verified", "info")
            else:
                archive = verified_archive(Path(cfg["archive_root"]), state.get("archive"))
                if action == "verify":
                    dispatch(config, "verify", archive)
                    state["verified_epoch"] = int(time.time())
                    notify(sink, "backup_verified", "info")
                else:
                    destination = prepare_restore(cfg, archive)
                    dispatch(config, "restore", archive, destination)
                    state["restore"] = destination.name
                    notify(sink, "restore_verified", "info")
                state[stage + "_failed"] = False
            save_state(status_file, state)
        except (OpsError, OSError, subprocess.SubprocessError, ValueError) as error:
            if isinstance(error, OpsError) and str(error) == "service_recovery_failed":
                state["service_recovery_failed"] = True
                notify(sink, "service_recovery_failed", "critical")
            if not saved:
                state[stage + "_failed"] = True
                notify(sink, stage + "_failed", "critical")
            save_state(status_file, state)
            raise


def execute_worker(action, paths):
    from app.conversation import backup

    if os.getuid() == 0:
        raise OpsError("worker_must_run_unprivileged")
    if action == "_create" and len(paths) == 2:
        result = backup.create(*paths)
    elif action == "_verify" and len(paths) == 1:
        result = backup.verify(*paths)
    elif action == "_restore" and len(paths) == 2:
        result = backup.restore(*paths)
    else:
        raise OpsError("invalid_worker_command")
    report = {"ok": bool(result)}
    if action in ("_create", "_verify"):
        report["cutoff_epoch"] = int(datetime.fromisoformat(result["created_utc"]).timestamp())
    print(json.dumps(report))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("startup", "monitor", "backup", "verify", "restore",
                                          "_create", "_verify", "_restore"))
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    sink = Journal()

    def interrupted(_signal, _frame):
        # A second stop cannot interrupt the restart attempt in the backup finally block.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise OpsError("maintenance_cancelled")

    if args.action == "backup":
        signal.signal(signal.SIGTERM, interrupted)
    try:
        if args.action == "startup":
            startup(os.environ["SORA_PROXY_SOCKET"], os.environ["SORA_HTTPS_ORIGIN"])
        elif args.action.startswith("_"):
            execute_worker(args.action, args.paths)
        else:
            config = parse_config(Path("/etc/sora/operations.toml"))
            if args.action == "monitor":
                monitor(config, OPS_STATE, Systemd(), sink)
            else:
                maintenance(config, OPS_STATE, args.action, Systemd(), sink)
    except Exception as error:
        if args.action == "monitor":
            notify(sink, "monitor_failed", "critical")
        safe_reasons = {"startup_readiness_failed", "services_not_active", "quiescence_not_verified",
                        "service_recovery_failed", "backup_capacity", "unexpected_backup_entry",
                        "backup_inventory_limit", "restore_capacity", "restore_inventory_limit",
                        "unexpected_restore_entry", "invalid_backup_metadata", "maintenance_cancelled",
                        "no_verified_backup", "worker_must_run_unprivileged"}
        reason = str(error) if isinstance(error, OpsError) and str(error) in safe_reasons else "operation_failed"
        print(json.dumps({"event": "operations_command_failed", "component": args.action,
                          "reason": reason}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
