"""Stage verified SORA releases and explicitly manage a dedicated Ubuntu host."""

import argparse
import grp
import hashlib
import ipaddress
import os
import platform
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib
from pathlib import Path

from deploy.sora import ops
from deploy.sora.release import ReleaseError

ROOT = Path("/opt/sora")
ENV = Path("/etc/sora/sora.env")
PROXY = Path("/etc/sora-proxy")
TEMPLATES = Path(__file__).resolve().parent
UNITS = ("sora.service", "sora-proxy.service", "sora-ops@.service",
         "sora-monitor.timer", "sora-backup.timer", "sora-backup-verify.timer")
V4_PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class ProvisionError(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise ProvisionError(reason)


def run(*args, timeout=60, cwd=None, env=None, umask=-1):
    return subprocess.run(args, check=True, capture_output=True, text=True,
                          timeout=timeout, cwd=cwd, env=env, umask=umask).stdout


def host_check():
    distro = platform.freedesktop_os_release()
    require(distro.get("ID") == "ubuntu" and distro.get("VERSION_ID") == "24.04"
            and platform.machine() == "x86_64", "unsupported_host")
    require(os.getuid() == 0 and Path("/run/systemd/system").is_dir(), "root_systemd_required")


def gate(args):
    require(args.apply, "future_host_apply_flag_required")
    host_check()


def sha(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value), "full_commit_sha_required")
    return value


def release_path(root, commit):
    path = root / "releases" / sha(commit)
    require(path.is_dir() and not path.is_symlink()
            and (path / ".sora-release").read_text().strip() == commit
            and (path / ".venv/bin/python").exists(), "release_not_verified")
    return path


def current(root):
    pointer = root / "current"
    if not pointer.is_symlink():
        require(not pointer.exists(), "invalid_release_pointer")
        return None
    target = pointer.resolve()
    require(target.parent == root / "releases", "invalid_release_pointer")
    return release_path(root, target.name)


def install_release(source, commit, root, python, *, execute=run):
    sha(commit)
    require(execute("git", "-C", str(source), "rev-parse", "--verify",
                    commit + "^{commit}").strip() == commit, "commit_mismatch")
    parent = root / "releases"
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / commit
    if os.path.lexists(target):
        return release_path(root, commit)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=parent) as scratch:
        stage = Path(scratch)
        contents = stage / "release"
        contents.mkdir(mode=0o755)
        archive = stage / "release.tar"
        execute("git", "-C", str(source), "archive", "--format=tar",
                "--output", str(archive), commit)
        with tarfile.open(archive) as bundle:
            entries = bundle.getmembers()
            require(all(entry.isfile() or entry.isdir() for entry in entries), "unsupported_archive_entry")
            bundle.extractall(contents, members=entries, filter="data")
        # Create the venv in its permanent path. Venv entry-point shebangs are absolute.
        contents.rename(target)
        install_dependencies(target, commit, python, execute)
    return target


def install_dependencies(target, commit, python, execute):
    execute(python, "-m", "venv", str(target / ".venv"), timeout=180, umask=0o022)
    interpreter = str(target / ".venv/bin/python")
    execute(interpreter, "-Im", "pip", "install", "--isolated", "--require-hashes",
            "--only-binary=:all:", "--index-url", "https://pypi.org/simple",
            "-r", str(target / "requirements-linux-cp312.lock"), timeout=900, umask=0o022)
    execute(interpreter, "-Im", "pip", "check")
    publish(target / ".sora-release", (commit + "\n").encode())


def install_artifact(source, commit, branch, archive, checksum, root, python, *, execute=run):
    from deploy.sora import release

    # Reject invalid input even if an installation with this SHA exists.
    files = release.verify(source, commit, branch, archive, checksum)
    root = root.absolute()
    parent = root / "releases"
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / commit
    if os.path.lexists(target):
        selected = release_path(root, commit)
        for name, data in files.items():
            path = selected / name
            require(path.is_file() and path.resolve() == path and path.read_bytes() == data,
                    "existing_release_artifact_differs")
        return selected
    with tempfile.TemporaryDirectory(prefix=".artifact-", dir=parent) as scratch:
        staged = Path(scratch) / "release"
        release.materialize(files, staged)
        staged.chmod(0o755)
        staged.rename(target)
        install_dependencies(target, commit, python, execute)
    return target


def publish(path, data, mode=0o644, *, group=-1):
    """Install only new files. Existing divergent configuration needs review."""
    if os.path.lexists(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == mode and (group == -1 or info.st_gid == group)
                and path.read_bytes() == data, "existing_configuration_differs")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(data)
        staged.flush()
        os.fchmod(staged.fileno(), mode)
        if group != -1:
            os.fchown(staged.fileno(), -1, group)
        os.fsync(staged.fileno())
        os.link(staged.name, path)


def private_network(value):
    network = ipaddress.IPv4Network(value)
    require(any(network.subnet_of(parent) for parent in V4_PRIVATE), "private_ipv4_required")
    return network


def render(templates, address, clients, admin, dns, ntp, host):
    address = ipaddress.IPv4Address(address)
    require(any(address in network for network in V4_PRIVATE), "private_ipv4_required")
    clients = private_network(clients)
    admin, dns, ntp = (ipaddress.IPv4Address(value) for value in (admin, dns, ntp))
    require(re.fullmatch(r"(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host)
            and host != "sora.example.test", "canonical_hostname_required")
    nginx = (templates / "nginx.conf").read_text()
    firewall = (templates / "sora-vps.nft").read_text()
    values = {"192.0.2.10": address, "198.51.100.0/24": clients,
              "203.0.113.10": admin, "192.0.2.53": dns, "192.0.2.123": ntp}
    pattern = re.compile("|".join(re.escape(key) for key in values))
    return (pattern.sub(lambda match: str(values[match[0]]), nginx).replace("sora.example.test", host),
            pattern.sub(lambda match: str(values[match[0]]), firewall))


def environment(path):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and stat.S_IMODE(meta.st_mode) == 0o600,
            "private_environment_required")
    values = {}
    with path.open() as source:
        for line in source:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            require(sep and re.fullmatch(r"[A-Z_][A-Z0-9_]*", key) and key not in values
                    and re.fullmatch(r"[A-Za-z0-9._:/-]*", value), "invalid_environment_assignment")
            require(key in {"MY_AGENT_DB", "MY_AGENT_PROVIDER", "MY_AGENT_MODEL", "MY_AGENT_TIMEOUT",
                            "GEMINI_API_KEY", "SORA_HTTPS_ORIGIN", "SORA_PROXY_SOCKET",
                            "SORA_MIN_FREE_MIB", "SORA_MAX_CONNECTIONS", "SORA_MAX_REQUESTS",
                            "SORA_MAX_STREAMS", "SORA_MAX_WORKERS", "SORA_REQUEST_SECONDS",
                            "SORA_STREAM_SECONDS"}, "unexpected_environment_key")
            values[key] = value
    return values


def matches_configuration(values, config):
    service = config["service"]
    database = Path(service["database"])
    require(service["socket"] == "/run/sora/origin/proxy.sock"
            and database.is_relative_to("/var/lib/sora")
            and ".." not in database.parts
            and values.get("MY_AGENT_DB") == service["database"]
            and values.get("SORA_PROXY_SOCKET") == service["socket"]
            and values.get("SORA_HTTPS_ORIGIN") == service["origin"], "inconsistent_service_configuration")


def service_user():
    account = pwd.getpwnam("sora")
    require(account.pw_uid != 0 and account.pw_gid == grp.getgrnam("sora").gr_gid
            and account.pw_shell == "/usr/sbin/nologin"
            and account.pw_dir == "/var/lib/sora", "unexpected_service_account")
    return account


def directory(path, mode, uid=0, gid=0):
    if not os.path.lexists(path):
        path.mkdir(mode=mode)
        os.chown(path, uid, gid)
        path.chmod(mode)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and (info.st_uid, info.st_gid) == (uid, gid)
            and stat.S_IMODE(info.st_mode) == mode, "unexpected_directory_permissions")


def bootstrap():
    # Package installation is an independently approved console step.
    require(all(shutil.which(program) for program in ("nginx", "nft", "sshd", "openssl", "setpriv")),
            "required_packages_missing")
    try:
        grp.getgrnam("sora")
    except KeyError:
        run("groupadd", "--system", "sora")
    try:
        pwd.getpwnam("sora")
    except KeyError:
        run("useradd", "--system", "--gid", "sora", "--home-dir", "/var/lib/sora",
            "--shell", "/usr/sbin/nologin", "sora")
    account = service_user()
    for path in (ROOT, ROOT / "releases"):
        directory(path, 0o755)
    directory(ENV.parent, 0o700)
    directory(PROXY, 0o750, gid=account.pw_gid)
    directory(ops.OPS_STATE, 0o700)
    for path in map(Path, ("/var/lib/sora", "/var/lib/sora/data", "/var/lib/sora/restores", "/var/backups/sora")):
        directory(path, 0o700, account.pw_uid, account.pw_gid)


def configure(args, release):
    templates = release / "deploy/sora"
    account = service_user()
    nginx, firewall = render(templates, args.address, args.clients, args.admin, args.dns, args.ntp, args.hostname)
    publish(PROXY / "nginx.conf", nginx.encode(), 0o640, group=account.pw_gid)
    publish(ENV.parent / "nginx.sha256", (hashlib.sha256(nginx.encode()).hexdigest() + "\n").encode(), 0o600)
    publish(ENV.parent / "sora-vps.nft", firewall.encode(), 0o600)
    if not os.path.lexists(ENV):
        publish(ENV, (templates / "sora.env.example").read_text().replace(
            "sora.example.test", args.hostname).encode(), 0o600)
    operations = ENV.parent / "operations.toml"
    if not os.path.lexists(operations):
        publish(operations, (templates / "operations.toml.example").read_text().replace(
            "sora.example.test", args.hostname).encode(), 0o600)
    for unit in UNITS:
        publish(Path("/etc/systemd/system") / unit, (templates / unit).read_bytes())
    run("systemctl", "daemon-reload")


def validate(release):
    values = environment(ENV)
    config = ops.parse_config(ENV.parent / "operations.toml")
    matches_configuration(values, config)
    host = values["SORA_HTTPS_ORIGIN"].removeprefix("https://")
    proxy_config = (PROXY / "nginx.conf").read_bytes()
    require(f"server_name {host};".encode() in proxy_config, "proxy_hostname_mismatch")
    require((ENV.parent / "nginx.sha256").read_text().strip() == hashlib.sha256(proxy_config).hexdigest(),
            "proxy_configuration_differs_from_reviewed_render")
    with tempfile.TemporaryDirectory(prefix="sora-proxy-check-", dir="/run") as scratch:
        account = service_user()
        os.chown(scratch, account.pw_uid, account.pw_gid)
        run(*as_service("nginx", "-t", "-p", scratch + "/", "-c", str(PROXY / "nginx.conf")))
        # RuntimeDirectory is created by systemd only when the unit starts.
        # Validate the app as the unprivileged user against a disposable equivalent.
        preflight = {**values, "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
                     "SORA_PROXY_SOCKET": str(Path(scratch) / "origin/proxy.sock")}
        run(*as_service(str(release / ".venv/bin/python"), "-m", "deploy.sora.preflight"),
            cwd=release, env=preflight)
    chain = str(PROXY / "tls/fullchain.pem")
    run("openssl", "x509", "-in", chain, "-noout", "-checkend", "86400")
    run("openssl", "verify", "-purpose", "sslserver", "-verify_hostname", host,
        "-CAfile", str(PROXY / "tls/ca.pem"), "-untrusted", chain, chain)
    return config


def as_service(*command):
    return ("/usr/bin/setpriv", "--reuid=sora", "--regid=sora", "--clear-groups", *command)


def stop(manager, *, allow_failed=False):
    manager.stop(ops.PROXY)
    manager.stop(ops.APP)
    for unit in (ops.PROXY, ops.APP):
        state = manager.show(unit)
        require(state.get("ActiveState") == "inactive" and state.get("MainPID") == "0"
                and (allow_failed or state.get("Result") == "success"), "clean_shutdown_required")


def health(config):
    service = config["service"]
    ops.startup(service["socket"], service["origin"])


def start(manager, config):
    manager.start(ops.APP)
    health(config)
    manager.start(ops.PROXY)


def select(root, release):
    require(release.parent == root / "releases", "invalid_release_pointer")
    with tempfile.TemporaryDirectory(prefix=".pointer-", dir=root) as scratch:
        pointer = Path(scratch) / "current"
        pointer.symlink_to(release)
        pointer.replace(root / "current")


def switch_release(root, release, manager, validate_release, *, backup, compatible, failed=False):
    old = current(root)
    config = validate_release(release)
    if old == release:
        start(manager, config)
        return
    if old is not None:
        require(compatible, "database_compatibility_confirmation_required")
        backup()
    else:
        require(all(manager.show(unit).get("ActiveState") in {"inactive", "failed"}
                    for unit in (ops.APP, ops.PROXY)), "unexpected_active_service")
    stop(manager, allow_failed=failed)
    select(root, release)
    # Failure is explicit. The operator can select the prior release after review.
    start(manager, config)


def execute(args):
    manager = ops.Systemd()
    command = args.command
    if command == "preflight":
        host_check()
        require(all(shutil.which(tool) for tool in ("nginx", "sshd", "nft", "openssl", "setpriv")),
                "required_packages_missing")
        require(sys.version_info[:2] == (3, 12), "python312_required")
        return
    if command in ("install", "install-artifact", "configure", "bootstrap", "activate", "rollback", "start",
                   "stop", "restart", "backup", "restore", "migrate"):
        gate(args)
    if command == "bootstrap":
        bootstrap()
        return
    if command in ("install", "install-artifact"):
        require(sys.version_info[:2] == (3, 12), "python312_required")
        with ops.operation_lock(ROOT):
            if command == "install":
                install_release(args.source, args.commit, ROOT, sys.executable)
            else:
                install_artifact(args.source, args.commit, args.branch, args.archive,
                                 args.sha256, ROOT, sys.executable)
        return
    if command == "configure":
        with ops.operation_lock(ROOT):
            configure(args, release_path(ROOT, args.commit))
        return
    if command == "status":
        print(current(ROOT).name if current(ROOT) else "unselected")
        for unit in (ops.APP, ops.PROXY):
            print(unit, manager.show(unit).get("ActiveState", "unknown"))
        return
    if command in ("activate", "rollback"):
        with ops.operation_lock(ROOT):
            release = release_path(ROOT, args.commit)
            prior = current(ROOT)
            transaction = ROOT / "release-change.json"
            failed = getattr(args, "use_pre_upgrade_backup", False)

            def backup():
                if failed:
                    state = ops.read_state(transaction)
                    require(prior is not None and state.get("previous") == release.name
                            and state.get("candidate") == prior.name
                            and state.get("archive") == ops.read_state(ops.OPS_STATE / "backup.json").get("archive"),
                            "pre_upgrade_backup_required")
                    run("systemctl", "start", "sora-ops@verify.service", timeout=8200)
                else:
                    run("systemctl", "start", "sora-ops@backup.service", timeout=8200)
                    state = ops.read_state(ops.OPS_STATE / "backup.json")
                    require(state.get("backup_failed") is False and state.get("archive"), "pre_upgrade_backup_required")
                    ops.save_state(transaction, {"previous": prior.name, "candidate": release.name,
                                                 "archive": state["archive"]})

            switch_release(ROOT, release, manager, validate, backup=backup,
                           compatible=args.confirm_compatible_data, failed=failed)
        return
    candidate = getattr(args, "commit", None)
    release = release_path(ROOT, candidate) if candidate else current(ROOT)
    require(release is not None, "no_active_release")
    if command == "validate":
        validate(release)
    elif command == "health":
        health(ops.parse_config(ENV.parent / "operations.toml"))
    elif command in ("stop", "start", "restart"):
        with ops.operation_lock(ROOT):
            if command == "stop":
                stop(manager)
            else:
                config = validate(current(ROOT))
                if command == "restart":
                    stop(manager)
                start(manager, config)
    elif command in ("backup", "restore"):
        run("systemctl", "start", f"sora-ops@{command}.service", timeout=8200)
    elif command == "migrate":
        with ops.operation_lock(ROOT), ops.operation_lock(ops.OPS_STATE):
            config = ops.parse_config(ENV.parent / "operations.toml")
            matches_configuration(environment(ENV), config)
            for unit in (ops.APP, ops.PROXY):
                state = manager.show(unit)
                require(state.get("ActiveState") == "inactive" and state.get("MainPID") == "0",
                        "clean_shutdown_required")
            root = Path(config["backup"]["restore_root"])
            require(re.fullmatch(r"restore-[A-Za-z0-9-]+", args.destination), "invalid_restore_name")
            migrate(release, args.archive, root / args.destination)


def migrate(release, archive, destination, *, execute=run):
    require(archive.is_absolute() and destination.is_absolute(), "absolute_migration_paths_required")
    interpreter = str(release / ".venv/bin/python")
    execute(*as_service(interpreter, "-m", "deploy.sora.ops", "_verify", str(archive)),
            cwd=release, timeout=900)
    execute(*as_service(interpreter, "-m", "deploy.sora.ops", "_restore", str(archive), str(destination)),
            cwd=release, timeout=900)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Allow mutation on an approved future Ubuntu host")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("preflight", "bootstrap", "start", "stop", "restart", "health",
                    "backup", "restore", "status"):
        sub.add_parser(command)
    validator = sub.add_parser("validate")
    validator.add_argument("--commit")
    install = sub.add_parser("install")
    install.add_argument("--source", type=Path, required=True)
    install.add_argument("--commit", required=True)
    artifact = sub.add_parser("install-artifact")
    artifact.add_argument("--source", type=Path, required=True)
    artifact.add_argument("--commit", required=True)
    artifact.add_argument("--branch", required=True)
    artifact.add_argument("--archive", type=Path, required=True)
    artifact.add_argument("--sha256", required=True)
    render_cli = sub.add_parser("configure")
    for name in ("commit", "address", "clients", "admin", "dns", "ntp", "hostname"):
        render_cli.add_argument("--" + name, required=True)
    for name in ("activate", "rollback"):
        switch = sub.add_parser(name)
        switch.add_argument("--commit", required=True)
        switch.add_argument("--confirm-compatible-data", action="store_true")
        if command == "rollback":
            switch.add_argument("--use-pre-upgrade-backup", action="store_true")
    migration = sub.add_parser("migrate")
    migration.add_argument("--commit")
    migration.add_argument("--archive", type=Path, required=True)
    migration.add_argument("--destination", required=True)
    args = parser.parse_args()
    try:
        execute(args)
    except (ProvisionError, ReleaseError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, EOFError, RecursionError, zlib.error,
            tarfile.TarError, subprocess.SubprocessError, ops.OpsError):
        print("provisioning_command_failed", file=sys.stderr)
        return 1
    print(args.command + "_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
