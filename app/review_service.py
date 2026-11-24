"""Local authenticated review service. Run as a dedicated non-root account."""
import argparse
import errno
import fcntl
import json
import os
import signal
import socket
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Lock
from time import monotonic

from app.core.config import reject_constant, unique_object
from app.security.audit import AuditError, canonical
from app.security.checkpoint import CheckpointAudit
from app.security.initialization import INTENT, initialize, require_ready
from app.security.review_events import ReviewEvents
from app.security.reviewer_auth import peer_uid
from app.workflows.durable_review import DurableReview, ReviewDenied

LIMIT = 128 * 1024


class SocketPathInUse(OSError):
    """The configured socket path already exists."""


def read_frame(connection):
    deadline = monotonic() + 3
    frame = bytearray()
    while len(frame) <= LIMIT:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Request deadline exceeded")
        connection.settimeout(remaining)
        chunk = connection.recv(min(8192, LIMIT + 1 - len(frame)))
        if not chunk:
            break
        frame.extend(chunk)
        if b"\n" in chunk:
            break
    if len(frame) > LIMIT or not frame.endswith(b"\n"):
        raise ValueError("Invalid frame")
    return frame


def exchange(connection, review, events=None, uid=None):
    action, operation = None, None
    try:
        if uid is None:
            uid = peer_uid(connection)
        frame = read_frame(connection)
        request = json.loads(frame.decode("utf-8"), object_pairs_hook=unique_object,
                             parse_constant=reject_constant)
        if not isinstance(request, dict):
            raise TypeError("Expected request object")
        action = request.get("action")
        response = review.handle(uid, request)
        operation = response.get("operation_id", request.get("operation_id"))
        outcome = response["status"]
    except ReviewDenied as error:
        outcome = "expired" if str(error) == "Review expired" else "denied"
        if outcome == "expired" or action == "preview":
            operation = request.get("operation_id")
        response = {"status": "blocked"}
    except AuditError:
        outcome, response = "storage_error", {"status": "blocked"}
    except TimeoutError:
        outcome, response = "read_timeout", {"status": "blocked"}
    except (OSError, ValueError, TypeError, KeyError, RecursionError, AttributeError):
        outcome, response = "invalid_request", {"status": "blocked"}
    reply(connection, events, uid, action, operation, outcome, response)


def reply(connection, events, uid, action, operation, outcome, response):
    try:
        if events is not None:
            events.write(uid, action, operation, outcome)
    except OSError:
        # Durable decision/submit events may already be committed. Keep their
        # response truthful and require an event record before returning a draft.
        if response["status"] in ("drafted", "pending") and action != "submit":
            response = {"status": "blocked"}
    try:
        connection.settimeout(1)
        connection.sendall(canonical(response).encode() + b"\n")
    except OSError:
        pass


@contextmanager
def trusted_directory(path, *, mode, gid=None):
    absolute = path.absolute()
    if ".." in absolute.parts or absolute == Path("/"):
        raise PermissionError("Unsafe service path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    # O_PATH permits traversal through trusted search-only ancestors.
    fd = os.open("/", flags | os.O_PATH)
    try:
        uid = os.geteuid()
        root = os.fstat(fd)
        if root.st_uid not in (0, uid) or root.st_mode & 0o022:
            raise PermissionError("Unsafe filesystem root")
        for part in absolute.parts[1:]:
            child = os.open(part, flags | os.O_PATH, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_uid not in (0, uid) or info.st_mode & 0o022:
                raise PermissionError("Unsafe service ancestor")
        if (info.st_uid != uid or stat.S_IMODE(info.st_mode) != mode
                or (gid is not None and info.st_gid != gid)):
            raise PermissionError("Unsafe service directory")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def service_lock(state_fd):
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open("service.lock", flags, 0o600, dir_fd=state_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid() or info.st_nlink != 1):
            raise PermissionError("Unsafe service lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def socket_info(name, directory_fd):
    return os.stat(name, dir_fd=directory_fd, follow_symlinks=False)


def same_socket(before, after):
    return stat.S_ISSOCK(after.st_mode) and os.path.samestat(before, after)


def remove_socket(name, directory_fd, original):
    try:
        if same_socket(original, socket_info(name, directory_fd)):
            os.unlink(name, dir_fd=directory_fd)
    except FileNotFoundError:
        pass


def serve(listener, review, events, stopped):
    workers, per_uid, rate = 16, 2, 30
    state_lock = Lock()
    active, arrivals = {}, {}
    window = 0.0

    def serve_peer(connection, uid):
        try:
            with connection:
                exchange(connection, review, events, uid)
        finally:
            with state_lock:
                active[uid] -= 1
                if not active[uid]:
                    del active[uid]

    listener.settimeout(0.2)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while not stopped():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            uid = None
            try:
                uid = peer_uid(connection)
                review.authorize(uid)
            except ReviewDenied:
                with connection:
                    reply(connection, events, uid, None, None, "unauthorized_peer", {"status": "blocked"})
                continue
            except (OSError, ValueError):
                with connection:
                    reply(connection, events, uid, None, None, "admission_error", {"status": "blocked"})
                continue
            with state_lock:
                now = monotonic()
                if now >= window + 60:
                    window = now
                    arrivals.clear()
                count = arrivals.get(uid, 0)
                outcome = "rate_limit" if count >= rate else "connection_limit"
                admitted = count < rate and sum(active.values()) < workers and active.get(uid, 0) < per_uid
                if admitted:
                    arrivals[uid] = count + 1
                    active[uid] = active.get(uid, 0) + 1
            if admitted:
                pool.submit(serve_peer, connection, uid)
            else:
                with connection:
                    reply(connection, events, uid, None, None, outcome, {"status": "blocked"})


def run(args):
    os.umask(0o077)
    with ExitStack() as stack:
        state_fd = stack.enter_context(trusted_directory(args.state, mode=0o700))
        stack.enter_context(service_lock(state_fd))
        state = Path(f"/proc/{os.getpid()}/fd/{state_fd}")
        database, anchor = state / "ledger.sqlite3", state / "checkpoint.json"
        if args.initialize:
            initialize(state)
            return
        if os.path.lexists(state / INTENT):
            initialize(state)
        require_ready(state)
        audit = CheckpointAudit(database, anchor)
        review = DurableReview(audit, state)
        review.config()
        audit.verify()
        directory_fd = stack.enter_context(
            trusted_directory(args.socket.parent, mode=0o2750, gid=args.socket_gid)
        )
        listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
        name = args.socket.name
        stopped = False

        def stop(signum, frame):
            nonlocal stopped
            stopped = True

        for kind in (signal.SIGINT, signal.SIGTERM):
            previous = signal.signal(kind, stop)
            stack.callback(signal.signal, kind, previous)
        # Linux resolves the bind through the already validated directory FD.
        # EADDRINUSE leaves the existing filesystem entry untouched.
        try:
            listener.bind(f"/proc/{os.getpid()}/fd/{directory_fd}/{name}")
        except OSError as error:
            if error.errno == errno.EADDRINUSE:
                raise SocketPathInUse from error
            raise
        original = socket_info(name, directory_fd)
        if not stat.S_ISSOCK(original.st_mode) or original.st_uid != os.geteuid() or original.st_gid != args.socket_gid:
            raise PermissionError("Unsafe socket ownership")
        node_fd = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=directory_fd)
        stack.callback(os.close, node_fd)
        stack.callback(remove_socket, name, directory_fd, original)
        if not same_socket(original, os.fstat(node_fd)):
            raise PermissionError("Unsafe socket identity")
        os.chmod(f"/proc/self/fd/{node_fd}", 0o660)
        current = socket_info(name, directory_fd)
        if not same_socket(original, current) or stat.S_IMODE(current.st_mode) != 0o660:
            raise PermissionError("Unsafe socket identity")
        listener.listen(16)
        serve(listener, review, ReviewEvents(state), lambda: stopped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--socket-gid", type=int, help="Expected group owning the socket directory")
    parser.add_argument("--initialize", action="store_true")
    args = parser.parse_args()
    if not hasattr(socket, "SO_PEERCRED") or os.geteuid() == 0:
        parser.error("A non-root Linux service account is required")
    if not args.initialize and (args.socket is None or args.socket_gid is None or args.socket_gid < 1):
        parser.error("--socket and a positive --socket-gid are required")
    if not args.initialize and (args.socket.name in ("", ".", "..") or len(os.fsencode(args.socket.absolute())) >= 108):
        parser.error("Invalid socket path")
    try:
        run(args)
    except SocketPathInUse:
        parser.exit(1, "Review socket path already exists\n")
    except (AuditError, OSError, ValueError):
        parser.exit(1, "Review service startup or runtime failed\n")


if __name__ == "__main__":
    main()
