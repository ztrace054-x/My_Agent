import fcntl
import http.client
import json
import logging
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.conversation import backup, providers, server as service
from app.conversation.auth import OwnerAuth, auth_path, initialize
from app.conversation.providers import ChatCompletions, Config
from app.conversation.store import Store


PASSWORD = "synthetic-only owner passphrase"
ORIGIN = "https://sora.example.test"


def eventually(check, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(.025)
    pytest.fail("condition did not become true")


class Provider:
    name, model, demo, configured, timeout = "fixture", "fixture", True, True, .6

    def __init__(self):
        self.calls = 0
        self.started = threading.Event()
        self.proceed = threading.Event()

    def stream(self, history, control):
        self.calls += 1
        yield "synthetic-private-output"
        self.started.set()
        while not self.proceed.wait(.015):
            control.check()
        if history[-1]["text"] == "fail":
            raise ValueError("synthetic-sensitive-provider-payload")


@contextmanager
def running(db, provider):
    server = service.make_server(db, provider, 0)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .025})
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.engine.shutdown()
        server.server_close()
        assert server.drain_connections(time.monotonic() + 2)
        server.db_lock.close()


def request(server, path, body=None, *, token=None):
    with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as conn:
        headers = {"Origin": f"http://127.0.0.1:{server.server_port}",
                   "X-MY-Agent": "1", "Content-Type": "application/json",
                   "Authorization": "Bearer synthetic-private-api-key"}
        if token:
            headers["Cookie"] = token
        conn.request("GET" if body is None else "POST", "/api/v1/" + path,
                     None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read()), response.headers


@pytest.mark.parametrize("outcome", ["completion", "timeout", "shutdown"])
def test_terminal_write_recovery_is_idempotent(tmp_path, monkeypatch, outcome):
    db = tmp_path / "test.sqlite3"
    initialize(auth_path(db), PASSWORD)
    provider = Provider()
    with running(db, provider) as server:
        engine = server.engine
        cid = engine.store.create()["id"]
        request_id = str(uuid.uuid4())
        finish = engine.store.finish
        fault = threading.Event()
        fault.set()
        failed = threading.Event()

        def injected(*args, **kwargs):
            if fault.is_set():
                failed.set()
                raise sqlite3.OperationalError("synthetic-private-io-detail")
            return finish(*args, **kwargs)

        monkeypatch.setattr(engine.store, "finish", injected)
        mid = engine.submit(cid, request_id, "synthetic-input")
        assert provider.started.wait(2)
        if outcome == "completion":
            provider.proceed.set()
        if outcome == "shutdown":
            assert engine.shutdown()
        assert failed.wait(3)
        eventually(lambda: mid in engine.pending)
        assert request(server, "health")[:2] == (200, {"status": "ok", "version": 1})
        status, result, _ = request(server, "ready")
        assert status == 503
        assert result["reason"] == ("draining" if outcome == "shutdown" else "storage_recovery")
        assert engine.submit(cid, request_id, "synthetic-input") == mid
        assert provider.calls == 1
        assert engine.store.message(mid)["state"] == "streaming"
        fault.clear()
        eventually(lambda: not engine.pending)
        row = engine.store.message(mid)
        expected = {"completion": ("completed", None), "timeout": ("failed", "provider_timeout"),
                    "shutdown": ("interrupted", "server_shutdown")}
        assert (row["state"], row["error"]) == expected[outcome]
        if outcome == "timeout":
            assert row["text"].startswith("synthetic-private-output\n\n")
            assert "does not establish a quota issue" in row["text"]
        else:
            assert row["text"] == "synthetic-private-output"
        with engine.store.tx(False) as conn:
            assert conn.execute("SELECT count(*) FROM events WHERE message=?", (mid,)).fetchone()[0] == 2
        assert engine.submit(cid, request_id, "synthetic-input") == mid
        assert provider.calls == 1
        if outcome != "shutdown":
            assert request(server, "ready")[:2] == (200, {"status": "ready"})


def test_readiness_and_structured_log_privacy(tmp_path, caplog):
    db = tmp_path / "test.sqlite3"
    provider = Provider()
    provider.proceed.set()
    with running(db, provider) as server:
        assert request(server, "ready")[:2] == (503, {"status": "unavailable", "reason": "owner_unavailable"})
        initialize(auth_path(db), PASSWORD)
        assert request(server, "ready")[0] == 200
        provider.configured = False
        assert request(server, "ready")[:2] == (200, {"status": "ready"})
        provider.configured = True
        with server.engine.store.tx():
            assert request(server, "ready")[1]["reason"] == "storage_unavailable"
        assert "OperationalError: database is locked" in caplog.text
        assert request(server, "ready")[0] == 200
        with caplog.at_level(logging.INFO, logger="sora.operations"):
            _, _, headers = request(server, "auth/login", {"password": PASSWORD})
            token = headers["Set-Cookie"].split(";", 1)[0]
            cid = request(server, "conversations", {}, token=token)[1]["id"]
            status, result, headers = request(server, f"conversations/{cid}/messages",
                {"text": "fail", "request_id": str(uuid.uuid4())}, token=token)
            assert status == 202
            cid = server.engine.store.create()["id"]
            mid = server.engine.submit(cid, str(uuid.uuid4()), "synthetic-private-prompt")
            eventually(lambda: not server.engine.active)
        records = [json.loads(record.message) for record in caplog.records if record.name == "sora.operations"]
        request_id = headers["X-Request-ID"]
        terminal = next(item for item in records if item.get("turn_id") == result["id"])
        assert terminal["request_id"] == request_id
        assert terminal["event"] == "turn_finished" and terminal["reason"] == "provider_error"
        assert terminal["duration_ms"] >= 0
        assert any(item.get("turn_id") == mid for item in records)
        for secret in (PASSWORD, token, token.partition("=")[2], "synthetic-private-prompt",
                       "synthetic-private-output", "synthetic-private-api-key",
                       "synthetic-sensitive-provider-payload"):
            assert secret not in caplog.text


def test_admission_and_stream_error_keep_health_and_cancel_responsive(tmp_path, monkeypatch, caplog):
    db = tmp_path / "test.sqlite3"
    initialize(auth_path(db), PASSWORD)
    provider = Provider()
    provider.timeout = 4
    monkeypatch.setattr(service, "MAX_REQUESTS", 1)
    monkeypatch.setattr(service, "MAX_STREAMS", 1)
    with running(db, provider) as server:
        token = "sora_session=" + OwnerAuth(auth_path(db)).login(PASSWORD)
        cid = server.engine.store.create()["id"]
        mid = server.engine.submit(cid, str(uuid.uuid4()), "stream")
        assert provider.started.wait(2)

        def open_stream(conn):
            conn.request("GET", f"/api/v1/messages/{mid}/events", headers={"Cookie": token})
            return conn.getresponse()

        with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as stream, \
             closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as other:
            response = open_stream(stream)
            assert response.status == 200
            assert b"synthetic-private-output" in response.readline()
            assert open_stream(other).status == 429
            assert server.request_slots.acquire(blocking=False)
            try:
                assert request(server, "conversations", token=token)[0] == 429
                assert request(server, "health")[0] == 200
                assert request(server, "ready")[0] == 200
                assert request(server, f"messages/{mid}/cancel", {}, token=token)[1]["state"] == "cancelled"
            finally:
                server.request_slots.release()
            assert b"cancelled" in response.read()
        eventually(lambda: not server.engine.active)

        provider.started.clear()
        mid = server.engine.submit(cid, str(uuid.uuid4()), "stream again")
        assert provider.started.wait(2)
        with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as stream:
            response = open_stream(stream)
            assert b"synthetic-private-output" in response.readline()
            with monkeypatch.context() as patch:
                def fail(_mid, *, timeout):
                    raise sqlite3.OperationalError("synthetic only")
                patch.setattr(server.engine.store, "message", fail)
                assert response.read() == b"\n"
        assert "OperationalError: SQLite error details redacted" in caplog.text
        assert "synthetic only" not in caplog.text
        provider.proceed.set()
        eventually(lambda: not server.engine.active)
        with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as stream:
            replay = open_stream(stream)
            assert replay.status == 200
            assert replay.read().count(b"synthetic-private-output") == 1


def test_stream_waits_for_a_brief_exclusive_conversation_writer(tmp_path, monkeypatch):
    db = tmp_path / "test.sqlite3"
    initialize(auth_path(db), PASSWORD)
    provider = Provider()
    provider.proceed.set()
    with running(db, provider) as server:
        token = "sora_session=" + OwnerAuth(auth_path(db)).login(PASSWORD)
        store = server.engine.store
        cid = store.create()["id"]
        mid = server.engine.submit(cid, str(uuid.uuid4()), "stream")
        eventually(lambda: not server.engine.active)
        read_started = threading.Event()
        message = store.message

        def observe_read(*args, **kwargs):
            read_started.set()
            return message(*args, **kwargs)

        def read_stream():
            with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as conn:
                conn.request("GET", f"/api/v1/messages/{mid}/events", headers={"Cookie": token})
                response = conn.getresponse()
                return response.status, response.read()

        monkeypatch.setattr(store, "message", observe_read)
        with ThreadPoolExecutor(max_workers=1) as worker, closing(sqlite3.connect(db)) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            result = worker.submit(read_stream)
            assert read_started.wait(2)
            # Hold longer than the ordinary 250 ms timeout, then let SSE proceed.
            with pytest.raises(TimeoutError):
                result.result(timeout=.45)
            writer.commit()
            status, events = result.result(timeout=3)
        assert status == 200
        assert b'"state": "completed"' in events


@pytest.mark.parametrize("phase", ["headers", "first_byte", "stream_idle", "cancel"])
def test_provider_deadline_or_cancel_releases_close_delimited_socket(tmp_path, monkeypatch, phase):
    monkeypatch.setattr(providers, "HEADER_SECONDS", .25)
    monkeypatch.setattr(providers, "FIRST_BYTE_SECONDS", .25)
    monkeypatch.setattr(providers, "IDLE_SECONDS", .25 if phase != "cancel" else 2)
    written = threading.Event()
    upstream_exit = threading.Event()

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            if phase != "headers":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if phase in ("stream_idle", "cancel"):
                    self.wfile.write(b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
                    self.wfile.flush()
            written.set()
            self.connection.settimeout(3)
            try:
                assert self.rfile.read(1) == b""
            finally:
                upstream_exit.set()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
        thread = threading.Thread(target=upstream.serve_forever)
        thread.start()
        try:
            provider = ChatCompletions(Config("Gemini fixture", "test",
                f"http://127.0.0.1:{upstream.server_port}", "synthetic-key", 2))
            with running(tmp_path / "test.sqlite3", provider) as server:
                engine = server.engine
                cid = engine.store.create()["id"]
                mid = engine.submit(cid, str(uuid.uuid4()), "prompt")
                assert written.wait(2)
                control = engine.active[mid][0]
                if phase == "cancel":
                    eventually(lambda: engine.store.message(mid)["text"] == "partial")
                    assert engine.cancel(mid) == "cancelled"
                assert upstream_exit.wait(2)
                eventually(lambda: not engine.active)
                assert engine.store.message(mid)["error"] == ("cancelled" if phase == "cancel" else "provider_timeout")
                if phase != "cancel":
                    assert control.failure_stage == phase
                with engine.store.tx(False) as conn:
                    assert conn.execute("SELECT count(*) FROM events WHERE message=?", (mid,)).fetchone()[0] == 2
        finally:
            upstream.shutdown()
            thread.join()


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("sora.example.test", timeout=2)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


@pytest.mark.parametrize(("secure", "write_failure"), [(False, False), (True, False), (True, True)])
def test_managed_signals_backup_and_restart(tmp_path, secure, write_failure):
    db = tmp_path / "conversation.sqlite3"
    initialize(auth_path(db), PASSWORD)
    socket_path = auth_path(db).parent / "proxy.sock"
    store = Store(db)
    db.chmod(0o600)
    saved_chat = store.create()["id"]
    saved, _ = store.reserve(saved_chat, "completed-turn", "question", "fixture", "fixture")
    store.finish(saved, "completed", text="Preserved completed answer")
    if secure:
        with closing(socket.socket(socket.AF_UNIX)) as stale:
            stale.bind(str(socket_path))
    else:
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
    launcher = """
import os
import sys
from pathlib import Path
from app.conversation.operations import configure
from app.conversation.server import make_server, serve
from test_operational_reliability import Provider
configure()
os.umask(0o077)
p = Provider()
p.timeout = 30
raise SystemExit(serve(make_server(Path(sys.argv[1]), p, int(sys.argv[2]),
                                   https_origin=sys.argv[3] or None)))
"""
    env = {**os.environ, "PYTHONPATH": "tests" + os.pathsep + str(Path.cwd())}
    args = [sys.executable, "-c", launcher, str(db), str(0 if secure else port), ORIGIN if secure else ""]
    logs = tmp_path / "service.log"
    with logs.open("w") as output, subprocess.Popen(args, env=env, stderr=output) as child:
        def send(path, body=None, cookie=None):
            if secure:
                conn = UnixHTTP(socket_path)
                origin = ORIGIN
            else:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                origin = f"http://127.0.0.1:{port}"
            with closing(conn):
                headers = {"Origin": origin, "X-MY-Agent": "1", "Content-Type": "application/json"}
                if cookie:
                    headers["Cookie"] = cookie
                conn.request("GET" if body is None else "POST", "/api/v1/" + path,
                             None if body is None else json.dumps(body), headers)
                res = conn.getresponse()
                return res.status, json.loads(res.read()), res.headers

        def ready():
            try:
                return send("ready")[0] == 200
            except OSError:
                return False

        try:
            eventually(ready)
            with pytest.raises((OSError, backup.RecoveryError)):
                backup.create(db, tmp_path / "busy")
            if secure:
                identity = socket_path.stat().st_ino
                with pytest.raises(BlockingIOError):
                    service.make_server(db.with_name("other.sqlite3"), Provider(), https_origin=ORIGIN)
                assert socket_path.stat().st_ino == identity

            headers = send("auth/login", {"password": PASSWORD})[2]
            cookie = headers["Set-Cookie"].split(";", 1)[0]
            cid = send("conversations", {}, cookie)[1]["id"]
            mid = send(f"conversations/{cid}/messages",
                       {"text": "active", "request_id": str(uuid.uuid4())}, cookie)[1]["id"]

            def saved_partial():
                with closing(sqlite3.connect(db)) as conn:
                    return conn.execute("SELECT text FROM messages WHERE id=?", (mid,)).fetchone()[0]

            eventually(saved_partial)
            with closing(sqlite3.connect(db)) as lock_writer:
                if write_failure:
                    lock_writer.execute("BEGIN IMMEDIATE")
                child.send_signal(signal.SIGTERM)
                child.send_signal(signal.SIGTERM)
                assert child.wait(timeout=6) == int(write_failure)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    assert not socket_path.exists()
    log = logs.read_text()
    assert '"event":"shutdown_finished"' in log
    if write_failure:
        assert '"event":"terminal_write_failed"' in log
        assert '"reason":"storage_recovery_pending"' in log
    with open(str(db) + ".lock", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    archive = tmp_path / "archive"
    backup.create(db, archive)
    backup.verify(archive)
    restored = Path(backup.restore(archive, tmp_path / "restored")["conversation_database"])
    row = Store(restored).message(mid)
    assert (row["state"], row["error"], row["text"]) == (
        "interrupted", "server_restart" if write_failure else "server_shutdown", "synthetic-private-output")
    assert Store(restored).message(saved)["text"] == "Preserved completed answer"
    assert Store(restored).message(saved)["state"] == "completed"
    assert not OwnerAuth(auth_path(restored)).valid(cookie.partition("=")[2])
    with running(db, Provider()) as reopened:
        assert request(reopened, "ready")[0] == 200


def test_refuses_live_unmanaged_unix_listener(tmp_path):
    db = tmp_path / "test.sqlite3"
    initialize(auth_path(db), PASSWORD)
    path = auth_path(db).parent / "proxy.sock"
    with closing(socket.socket(socket.AF_UNIX)) as live:
        live.bind(str(path))
        live.listen()
        identity = path.stat().st_ino
        with pytest.raises(OSError):
            service.make_server(db, Provider(), https_origin=ORIGIN)
        assert path.stat().st_ino == identity


def test_connection_deadline_releases_job_while_dns_is_blocked(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(providers, "CONNECT_SECONDS", .2)

    def blocked_dns(*args, **kwargs):
        entered.set()
        release.wait(3)
        raise socket.gaierror("synthetic DNS failure")

    monkeypatch.setattr(socket, "getaddrinfo", blocked_dns)
    provider = ChatCompletions(Config("Gemini fixture", "test", "http://localhost:9",
                                      "synthetic-key", 2))
    try:
        with running(tmp_path / "test.sqlite3", provider) as server:
            engine = server.engine
            cid = engine.store.create()["id"]
            mid = engine.submit(cid, str(uuid.uuid4()), "prompt")
            assert entered.wait(2)
            eventually(lambda: not engine.active, timeout=1)
            assert engine.store.message(mid)["error"] == "provider_timeout"
    finally:
        release.set()


def test_cancellation_timeout_race_has_one_terminal_write(tmp_path):
    provider = Provider()
    provider.timeout = .25
    with running(tmp_path / "test.sqlite3", provider) as server:
        engine = server.engine
        cid = engine.store.create()["id"]
        mid = engine.submit(cid, str(uuid.uuid4()), "prompt")
        assert provider.started.wait(2)
        control = engine.active[mid][0]
        barrier = threading.Barrier(3)

        def stop(reason):
            barrier.wait()
            control.stop(reason)

        cancel = threading.Thread(target=stop, args=("cancelled",))
        timeout = threading.Thread(target=stop, args=("provider_timeout",))
        cancel.start()
        timeout.start()
        barrier.wait()
        cancel.join()
        timeout.join()
        eventually(lambda: not engine.active)
        row = engine.store.message(mid)
        assert (row["state"], row["error"]) in {("cancelled", "cancelled"), ("failed", "provider_timeout")}
        with engine.store.tx(False) as conn:
            assert conn.execute("SELECT count(*) FROM events WHERE message=?", (mid,)).fetchone()[0] == 2


def test_conversation_pages_bound_rows_and_preserve_history(tmp_path, monkeypatch):
    db = tmp_path / "test.sqlite3"
    initialize(auth_path(db), PASSWORD)
    token = "sora_session=" + OwnerAuth(auth_path(db)).login(PASSWORD)
    monkeypatch.setattr(service, "PAGE_SIZE", 2)
    with running(db, Provider()) as server:
        store = server.engine.store
        ids = [store.create()["id"] for _ in range(3)]
        assert [row["id"] for row in request(server, "conversations", token=token)[1]] == ids[:0:-1]
        assert [row["id"] for row in request(server, "conversations?offset=2", token=token)[1]] == ids[:1]
        for index in range(2):
            mid, _ = store.reserve(ids[0], str(uuid.uuid4()), f"question {index}", "fixture", "fixture")
            store.finish(mid, "completed", text=f"answer {index}")
        page = "conversations/" + ids[0]
        rows = request(server, page, token=token)[1]["messages"]
        assert [row["text"] for row in rows] == ["question 1", "answer 1"]
        older = request(server, f"{page}?before={rows[0]['seq']}", token=token)[1]["messages"]
        assert [row["text"] for row in older] == ["question 0", "answer 0"]
        assert request(server, f"{page}?before=-1", token=token)[0] == 400
