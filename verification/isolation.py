"""Read-only isolation checks in fresh, real Linux login sessions."""
import argparse
import errno
import json
import os
import socket
import stat
import struct
from pathlib import Path

from app.review_client import call

ROLES = {"service", "reviewer", "submitter", "outsider"}
DENIED = {errno.EACCES, errno.EPERM}


def checked_path(path):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Absolute paths without parent references required")
    return path


def acl_permissions(path, attribute):
    try:
        data = os.getxattr(path, attribute, follow_symlinks=False)
    except OSError as error:
        if error.errno == errno.ENODATA:
            return None
        raise
    if len(data) < 4 or data[:4] != b"\x02\x00\x00\x00" or (len(data) - 4) % 8:
        raise ValueError("Invalid Linux POSIX ACL")
    permissions = {}
    for tag, mode, identifier in struct.iter_unpack("<HHI", data[4:]):
        if tag not in (1, 2, 4, 8, 16, 32) or mode > 7:
            raise ValueError("Unknown Linux POSIX ACL entry")
        permissions[tag] = permissions.get(tag, 0) | mode
    if not {1, 4, 32} <= permissions.keys():
        raise ValueError("Incomplete Linux POSIX ACL")
    return permissions


def metadata(path, trusted):
    info = path.lstat()
    if info.st_uid not in trusted:
        raise PermissionError("Untrusted filesystem owner")
    if stat.S_ISLNK(info.st_mode):
        return info
    if info.st_mode & 0o022:
        raise PermissionError("Protected path grants group or other write")
    acl = acl_permissions(path, "system.posix_acl_access")
    if acl is not None:
        group_class = acl.get(16, acl[4])
        if (group_class | acl[32]) & 2:
            raise PermissionError("Access ACL grants untrusted write")
    if stat.S_ISDIR(info.st_mode):
        default = acl_permissions(path, "system.posix_acl_default")
        if default is not None and (default.get(16, default[4]) | default[32]) & 2:
            raise PermissionError("Default ACL permits untrusted descendant writes")
    return info

def ancestors(path, trusted):
    for parent in reversed(path.parents):
        if not stat.S_ISDIR(metadata(parent, trusted).st_mode):
            raise ValueError("Non-directory or symlink ancestor")


def tree(path, trusted):
    ancestors(path, trusted)
    if not stat.S_ISDIR(metadata(path, trusted).st_mode):
        raise ValueError("Protected root must be a real directory")
    for root, dirs, files in os.walk(path, followlinks=False, onerror=raise_walk_error):
        for name in dirs + files:
            node = Path(root) / name
            info = metadata(node, trusted)
            if stat.S_ISLNK(info.st_mode):
                target = node.resolve(strict=True)
                ancestors(target, trusted)
                destination = metadata(target, trusted)
                if stat.S_ISDIR(destination.st_mode) and target.is_relative_to(path):
                    continue
                if not stat.S_ISREG(destination.st_mode) or destination.st_nlink != 1:
                    raise ValueError("Unexpected symlink destination")
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1:
                    raise ValueError("Unexpected hard link")
            elif not stat.S_ISDIR(info.st_mode):
                raise ValueError("Unexpected protected file type")


def raise_walk_error(error):
    raise error


def expect_denied(operation):
    try:
        result = operation()
    except OSError as error:
        if error.errno in DENIED:
            return errno.errorcode[error.errno]
        raise
    if type(result) is int:
        os.close(result)
    raise PermissionError("Unexpected permission granted")


def fixture(path):
    config = json.loads(path.read_text())
    roles = config["roles"]
    if roles.keys() != ROLES:
        raise ValueError("Four role mappings required")
    uids = [value["uid"] for value in roles.values()]
    if any(type(uid) is not int or uid <= 0 for uid in uids) or len(set(uids)) != 4:
        raise ValueError("Four distinct non-root UIDs required")
    socket_gid = config["socket_gid"]
    if type(socket_gid) is not int or socket_gid < 1:
        raise ValueError("Positive socket group required")
    for name, role in roles.items():
        if any(type(gid) is not int or gid < 1 for gid in [role["gid"], *role["groups"]]):
            raise ValueError("Positive, numeric group identities required")
        membership = socket_gid in {role["gid"], *role["groups"]}
        if membership != (name != "outsider"):
            raise ValueError("Incorrect socket group mapping")
    return config


def identify(role):
    if (os.getuid(), os.geteuid(), os.getgid(), os.getegid(), set(os.getgroups())) != (
        role["uid"], role["uid"], role["gid"], role["gid"], set(role["groups"]),
    ):
        raise PermissionError("Current session does not match the declared identity")


def verify(args):
    config = fixture(args.fixture)
    roles = config["roles"]
    identify(roles[args.role])
    service_uid = roles["service"]["uid"]
    trusted = {0}
    ancestors(args.fixture, trusted)
    if not stat.S_ISREG(metadata(args.fixture, trusted).st_mode):
        raise ValueError("Fixture must be a protected regular file")
    state = checked_path(config["state"])
    endpoint = checked_path(config["socket"])
    ancestors(state, {0, service_uid})
    # The socket parent itself may be invisible to the outsider. Its direct
    # metadata is checked in the service session and by both allowed clients.
    ancestors(endpoint.parent, {0, service_uid})
    state_info = state.lstat()
    if (not stat.S_ISDIR(state_info.st_mode) or state_info.st_uid != service_uid
            or stat.S_IMODE(state_info.st_mode) != 0o700):
        raise PermissionError("Missing or insecure state directory")
    status = {"role": args.role, "uid": os.geteuid(), "groups": sorted(os.getgroups())}
    for key in ("project", "venv"):
        tree(checked_path(config[key]), trusted)
    socket_parent = endpoint.parent.lstat()
    if (not stat.S_ISDIR(socket_parent.st_mode) or socket_parent.st_uid != service_uid
            or socket_parent.st_gid != config["socket_gid"]
            or stat.S_IMODE(socket_parent.st_mode) != 0o2750):
        raise PermissionError("Invalid socket parent")
    if args.role == "service":
        if acl_permissions(state, "system.posix_acl_default") is not None:
            raise PermissionError("Private state has a default ACL")
        access = json.loads((state / "access.json").read_text())
        if access != {"reviewers": [roles["reviewer"]["uid"]], "submitters": [roles["submitter"]["uid"]]}:
            raise ValueError("Service allowlist differs from the acceptance fixture")
        storage = "NOT RUN"
        if (state / "ledger.sqlite3").exists():
            for name in ("ledger.sqlite3", "checkpoint.json", "checkpoint.json.lock", "access.json", "scope.json"):
                info = metadata(state / name, {service_uid})
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                    raise PermissionError("Unsafe private state file")
            storage = "PASS"
        return {**status, "allowlist": "PASS", "storage": storage}
    for target in (endpoint.parent, checked_path(config["project"]), checked_path(config["venv"])):
        if os.access(target, os.W_OK, effective_ids=True):
            raise PermissionError("Client can write a protected directory")
    status["state_read"] = expect_denied(lambda: os.listdir(state))
    status["state_traverse"] = expect_denied(lambda: (state / "access.json").lstat())
    for name in ("ledger.sqlite3", "checkpoint.json", "checkpoint.json.lock", "access.json", "scope.json"):
        for label, mode in (("read", os.O_RDONLY), ("write", os.O_WRONLY)):
            status[f"state_{label}_{name}"] = expect_denied(
                lambda name=name, mode=mode: os.open(state / name, mode | os.O_NOFOLLOW)
            )
    if args.role == "outsider":
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            status["socket_connect"] = expect_denied(lambda: client.connect(str(endpoint)))
        return status
    if args.request is None or not args.expect:
        raise ValueError("Run a real role request with --request and --expect")
    response = call(str(endpoint), args.request, service_uid=service_uid)
    if response.get("status") != args.expect:
        raise ValueError("Unexpected application authorization outcome")
    status["request_outcome"] = response["status"]
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=sorted(ROLES))
    parser.add_argument("--fixture", type=lambda path: checked_path(path), required=True)
    parser.add_argument("--request", type=json.loads, help="Synthetic JSON request")
    parser.add_argument("--expect")
    args = parser.parse_args()
    try:
        result = verify(args)
    except (OSError, ValueError, KeyError, TypeError) as error:
        code = errno.errorcode.get(error.errno) if isinstance(error, OSError) else None
        print(json.dumps({"result": "FAIL", "role": args.role, "category": type(error).__name__, "errno": code}))
        return 1
    print(json.dumps({"result": "PASS", **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
