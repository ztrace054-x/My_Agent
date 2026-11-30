"""Verify a Linux review-service PID and its owned listening socket."""
import argparse
import json
import os
import stat
from pathlib import Path


def process_start(process):
    return int((process / "stat").read_text().rsplit(")", 1)[1].split()[19])


def inspect(pid, state, socket, gid, expected_start=None):
    uid = os.geteuid()
    if uid == 0 or pid <= 0:
        raise PermissionError("Use the dedicated service login")
    process = Path(f"/proc/{pid}")
    start = process_start(process)
    if expected_start is not None and start != expected_start:
        raise ValueError("Process start time changed")
    status = (process / "status").read_text().splitlines()
    uids = next(line for line in status if line.startswith("Uid:")).split()[1:]
    argv = (process / "cmdline").read_bytes().split(b"\0")
    if len(uids) != 4 or any(int(candidate) != uid for candidate in uids):
        raise PermissionError("Unexpected process identity")
    if b"-m" not in argv or argv[argv.index(b"-m") + 1] != b"app.review_service":
        raise ValueError("Unexpected executable invocation")
    for path, kind, mode, group in (
        (state, stat.S_ISDIR, 0o700, None),
        (socket.parent, stat.S_ISDIR, 0o2750, gid),
        (socket, stat.S_ISSOCK, 0o660, gid),
    ):
        info = path.lstat()
        if (not kind(info.st_mode) or stat.S_IMODE(info.st_mode) != mode or info.st_uid != uid
                or (group is not None and info.st_gid != group)):
            raise PermissionError("Unsafe service path")
    if not (state / "ledger.sqlite3").is_file() or not (state / "checkpoint.json").is_file():
        raise ValueError("Missing service storage")
    node = info
    descriptors = set()
    pinned_node = pinned_state = False
    state_node = state.lstat()
    for descriptor in (process / "fd").iterdir():
        try:
            descriptors.add(os.readlink(descriptor))
            descriptor_info = descriptor.stat()
            if stat.S_ISSOCK(descriptor_info.st_mode) and os.path.samestat(node, descriptor_info):
                pinned_node = True
            if stat.S_ISDIR(descriptor_info.st_mode) and os.path.samestat(state_node, descriptor_info):
                pinned_state = True
        except FileNotFoundError:
            continue
    expected_socket = None
    for row in (process / "net" / "unix").read_text().splitlines()[1:]:
        values = row.split(maxsplit=7)
        if len(values) != 8:
            continue
        _, _, _, flags, kind, connection, inode, path = values
        if (kind != "0001" or connection != "01" or not int(flags, 16) & 0x10000
                or f"socket:[{inode}]" not in descriptors):
            continue
        try:
            if os.path.samestat(node, Path(path).stat()):
                expected_socket = inode
                break
        except OSError:
            continue
    if (expected_socket is None or not pinned_node or not pinned_state
            or not os.path.samestat(node, socket.lstat()) or process_start(process) != start):
        raise ValueError("Listening socket has no stable association with PID")
    return {"pid": pid, "uid": uid, "start_ticks": start,
            "socket_inode": node.st_ino, "socket_device": node.st_dev, "kernel_socket_inode": expected_socket}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--socket-gid", type=int, required=True)
    parser.add_argument("--start-ticks", type=int)
    args = parser.parse_args()
    try:
        result = inspect(args.pid, args.state, args.socket, args.socket_gid, args.start_ticks)
    except (OSError, ValueError, StopIteration, IndexError) as error:
        print(json.dumps({"result": "FAIL", "category": type(error).__name__}))
        return 1
    print(json.dumps({"result": "PASS", **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
