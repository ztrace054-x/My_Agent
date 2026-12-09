import http.client
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time
import uuid
from base64 import b64encode
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from app.conversation.auth import auth_path, initialize
from app.conversation.providers import InvalidProfile
from app.conversation.server import make_server
from deploy.sora import ops
from deploy.sora.preflight import check


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "deploy" / "sora"
HOST = "sora.example.test"
PASSWORD = "synthetic deployment fixture passphrase"


def service_environment(db, path, origin):
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "MY_AGENT_PROVIDER": "Gemini",
            "MY_AGENT_MODEL": "gemini-2.5-flash", "GEMINI_API_KEY": "synthetic-deployment-fixture",
            "MY_AGENT_DB": str(db), "SORA_PROXY_SOCKET": str(path), "SORA_HTTPS_ORIGIN": origin,
            "SORA_MIN_FREE_MIB": "1"}


def test_deployment_preflight_requires_private_state_and_config(tmp_path, monkeypatch):
    database = tmp_path / "data" / "chat.sqlite3"
    socket_path = tmp_path / "runtime" / "origin" / "proxy.sock"
    socket_path.parent.parent.mkdir(mode=0o700)
    if os.getuid() == 0:
        pytest.skip("Production preflight requires an unprivileged UID")
    monkeypatch.setenv("SORA_HTTPS_ORIGIN", "https://" + HOST)
    monkeypatch.setenv("MY_AGENT_DB", str(database))
    monkeypatch.setenv("SORA_PROXY_SOCKET", str(socket_path))
    monkeypatch.setenv("MY_AGENT_PROVIDER", "Gemini")
    monkeypatch.setenv("MY_AGENT_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("MY_AGENT_TIMEOUT", "30")
    monkeypatch.setenv("MY_AGENT_BASE_URL", "")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-deployment-fixture")
    monkeypatch.setenv("SORA_MIN_FREE_MIB", "1")
    assert check() == "owner_initialization_required"
    initialize(auth_path(database), PASSWORD)
    assert check() is None
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert check() is None
    monkeypatch.setenv("MY_AGENT_MODEL", "invalid-model")
    assert check() == "gemini_configuration_required"
    monkeypatch.setenv("MY_AGENT_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("SORA_MIN_FREE_MIB", "1048576")
    usage = shutil.disk_usage(database.parent)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage._replace(free=0))
    assert check() == "insufficient_state_disk_space"


@pytest.mark.parametrize("origin", [
    "https://sora.example.test/path", "https://owner@sora.example.test",
    "https://sora.example.test:443", "https://sora.example.test:65536",
    "https://sora.example.test?query", "https://",
])
def test_preflight_rejects_origins_the_server_cannot_bind(origin, tmp_path, monkeypatch):
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    monkeypatch.setenv("SORA_HTTPS_ORIGIN", origin)
    monkeypatch.setenv("MY_AGENT_DB", str(tmp_path / "state" / "chat.sqlite3"))
    monkeypatch.setenv("SORA_PROXY_SOCKET", str(tmp_path / "runtime" / "proxy.sock"))
    assert check() == "private_proxy_configuration_required"
    assert not (tmp_path / "state").exists()
    assert not (tmp_path / "runtime").exists()


@pytest.mark.parametrize(("health", "ready", "expected_routes"), [
    ((200, {"status": "ok"}), (200, {"status": "ready"}), ["health", "ready"]),
    ((200, {"status": "ready"}), (200, {"status": "ready"}), ["health"]),
    ((200, {"status": "ok"}), (200, {"status": "unavailable"}), ["health", "ready"]),
    ((200, {"status": "ok"}), (503, {"status": "ready"}), ["health", "ready"]),
])
def test_startup_requires_expected_health_and_readiness(health, ready, expected_routes, monkeypatch):
    seen = []
    ticks = iter((0, 0, 1))

    def probe(_path, _origin, route):
        seen.append(route)
        return {"health": health, "ready": ready}[route]

    monkeypatch.setattr(ops, "probe", probe)
    monkeypatch.setattr(ops.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(ops.time, "sleep", lambda _: None)
    if health == (200, {"status": "ok"}) and ready == (200, {"status": "ready"}):
        ops.startup("/synthetic/proxy.sock", "https://sora.example.test", seconds=1)
    else:
        with pytest.raises(ops.OpsError, match="startup_readiness_failed"):
            ops.startup("/synthetic/proxy.sock", "https://sora.example.test", seconds=1)
    assert seen == expected_routes


def test_proxy_socket_requires_https(tmp_path):
    with pytest.raises(ValueError, match="requires an HTTPS origin"):
        make_server(tmp_path / "chat.sqlite3", InvalidProfile(), proxy_socket=tmp_path / "proxy.sock")


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="systemd-analyze unavailable")
def test_units_pass_systemd_verification(tmp_path):
    for name in ("sora.service", "sora-proxy.service"):
        template = (TEMPLATES / name).read_text()
        # Keep every service directive. Substitute binaries available on the verifier.
        executable = shutil.which("nginx") or "/bin/true"
        rendered = template.replace("/opt/sora/current/.venv/bin/python", sys.executable)
        rendered = rendered.replace("/usr/sbin/nginx", executable)
        (tmp_path / name).write_text(rendered)
    check_result = subprocess.run(
        ["systemd-analyze", "verify", "sora.service", "sora-proxy.service"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30,
    )
    assert check_result.returncode == 0, check_result.stderr
    assert not check_result.stderr, check_result.stderr


@contextmanager
def child(args, **kwargs):
    with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)


def wait_ready(probe, process):
    deadline = time.monotonic() + 8
    while process.poll() is None and time.monotonic() < deadline:
        try:
            if probe():
                return
        except (ConnectionError, OSError, http.client.HTTPException):
            pass
        time.sleep(.05)
    pytest.fail("Isolated service did not become ready")


def local_ports():
    with closing(socket.socket()) as tls, closing(socket.socket()) as redirect:
        for listener in (tls, redirect):
            listener.bind(("127.0.0.1", 0))
        return tls.getsockname()[1], redirect.getsockname()[1]


class PrivateHTTPS(http.client.HTTPSConnection):
    def connect(self):
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout,
                                       source_address=self.source_address)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


APPLICATION_FIXTURE = """
from app.conversation import server

class SyntheticProvider:
    name, model, demo, configured, timeout = "fixture", "fixture", True, True, 15
    def stream(self, history, control):
        yield "fixture-prefix"
        if history[-1]["text"] == "interrupt this turn":
            control.event.wait(12)
            control.check()
        yield " fixture-end"

server.configured_provider = SyntheticProvider
server.main()
"""


@pytest.mark.skipif(not all(shutil.which(tool) for tool in ("nginx", "openssl")),
                    reason="Nginx and OpenSSL are required for real proxy rehearsal")
def test_private_tls_proxy_backup_and_rollback(tmp_path):
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    nginx = runtime / "nginx"
    nginx.mkdir(mode=0o700)
    origin_socket = runtime / "origin" / "proxy.sock"
    database = tmp_path / "data" / "chat.sqlite3"
    database.parent.mkdir(mode=0o700)
    initialize(auth_path(database), PASSWORD)
    tls_port, redirect_port = local_ports()
    hostname = f"{HOST}:{tls_port}"
    origin = "https://" + hostname
    certificate = nginx / "server.crt"
    key = nginx / "server.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=" + HOST, "-addext", "subjectAltName=DNS:" + HOST,
                    "-keyout", str(key), "-out", str(certificate)],
                   check=True, capture_output=True, timeout=20)
    rendered = (TEMPLATES / "nginx.conf").read_text()
    rendered = (rendered.replace("192.0.2.10:80;", f"127.0.0.1:{redirect_port};")
                .replace("192.0.2.10:443 ssl", f"127.0.0.1:{tls_port} ssl")
                .replace("198.51.100.0/24", "127.0.0.1/32")
                .replace('!= "sora.example.test"', f'!= "{hostname}"')
                .replace("https://sora.example.test$request_uri", origin + "$request_uri")
                .replace("/etc/sora-proxy/tls/fullchain.pem", str(certificate))
                .replace("/etc/sora-proxy/tls/privkey.pem", str(key)))

    def nginx_command(name, path):
        conf = nginx / (name + ".conf")
        conf.write_text(rendered.replace("/run/sora/origin/proxy.sock", str(path)))
        args = ["nginx", "-p", str(nginx) + "/", "-c", str(conf)]
        subprocess.run([*args, "-t"], check=True, capture_output=True, timeout=10)
        return args

    nginx_args = nginx_command("candidate", origin_socket)
    tls_context = ssl.create_default_context(cafile=str(certificate))

    def connection(source=None):
        return PrivateHTTPS(HOST, tls_port, context=tls_context, timeout=3, source_address=source)

    def request(path, body=None, cookie=None, **extra):
        headers = {"Host": hostname, **extra}
        if body is not None:
            headers.update({"Origin": origin, "Content-Type": "application/json", "X-MY-Agent": "1"})
        if cookie:
            headers["Cookie"] = cookie
        with closing(connection()) as client:
            client.request("GET" if body is None else "POST", "/api/v1/" + path,
                           None if body is None else json.dumps(body), headers)
            response = client.getresponse()
            data = response.read()
            return response.status, data, response.headers

    def login():
        status, _, headers = request("auth/login", {"password": PASSWORD})
        assert status == 200
        cookie = headers["Set-Cookie"]
        assert cookie.startswith("__Host-sora_session=")
        assert "Secure" in cookie
        return cookie.split(";", 1)[0]

    def submit(cid, text, cookie):
        status, body, _ = request(f"conversations/{cid}/messages",
                                 {"text": text, "request_id": str(uuid.uuid4())}, cookie)
        assert status == 202
        return json.loads(body)["id"]

    def start_env(db):
        return service_environment(db, origin_socket, origin)

    # A local operator can supply an archived Phase 13 release. The automated
    # fixture otherwise exercises a compatible release pointer without Git history.
    legacy_release = os.environ.get("SORA_TEST_PHASE13_RELEASE")
    prior_release = os.environ.get("SORA_TEST_PREVIOUS_RELEASE")
    candidate = Path(os.environ["SORA_TEST_CANDIDATE_RELEASE"]) if os.environ.get("SORA_TEST_CANDIDATE_RELEASE") else ROOT
    releases = tmp_path / "releases"
    for name, source in (("previous", prior_release or legacy_release or ROOT), ("candidate", candidate)):
        release = releases / name
        release.mkdir(parents=True)
        (release / "source").symlink_to(source)
        (release / "start.py").write_text(APPLICATION_FIXTURE)
    current = tmp_path / "current"

    def select_release(name):
        staged = tmp_path / "current.next"
        staged.symlink_to(releases / name)
        staged.replace(current)

    env = start_env(database)
    env["PYTHONPATH"] = str(current / "source")
    app = [sys.executable, str(current / "start.py")]
    candidate_app = [str(candidate / ".venv/bin/python"), str(current / "start.py")] if candidate != ROOT else app

    def recovery(*args):
        output = subprocess.check_output([sys.executable, "-m", "app.conversation.backup", *args],
                                         timeout=15)
        return json.loads(output)

    baseline_chat = None
    if prior_release:
        select_release("previous")
        with child(app, env=env, cwd=tmp_path) as previous:
            wait_ready(origin_socket.exists, previous)
            with child(nginx_args) as proxy:
                wait_ready(lambda: request("ready")[0] == 200, proxy)
                session = login()
                status, body, _ = request("conversations", {}, session)
                assert status == 201
                baseline_chat = json.loads(body)["id"]
                mid = submit(baseline_chat, "previous release completed turn", session)
                assert b"completed" in request(f"messages/{mid}/events", cookie=session)[1]
            previous.send_signal(signal.SIGTERM)
            assert previous.wait(timeout=7) == 0
        assert not origin_socket.exists()
        baseline_archive = tmp_path / "pre-upgrade"
        recovery("create", "--db", str(database), "--quiesced", "--output", str(baseline_archive))
        recovery("verify", str(baseline_archive))

    select_release("candidate")
    with child(candidate_app, env=env, cwd=tmp_path) as service:
        wait_ready(lambda: origin_socket.stat().st_mode & 0o777 == 0o600, service)
        assert origin_socket.stat().st_mode & 0o777 == 0o600
        assert origin_socket.parent.stat().st_mode & 0o777 == 0o700
        with child(nginx_args) as proxy:
            wait_ready(lambda: request("ready")[0] == 200, proxy)
            with closing(http.client.HTTPConnection("127.0.0.1", redirect_port, timeout=3)) as client:
                client.request("GET", "/?fixture=1")
                redirect = client.getresponse()
                assert redirect.status == 308
                assert redirect.getheader("Location") == origin + "/?fixture=1"
            assert request("health")[0] == 200
            assert request("operations")[0] == 404
            with closing(connection(("127.0.0.2", 0))) as denied:
                denied.request("GET", "/api/v1/health", headers={"Host": hostname})
                assert denied.getresponse().status == 403
            assert request("health", Host="unexpected.example.test")[0] == 421
            assert request("auth/login", {"password": "x" * 33000})[0] == 413
            assert request("conversations", **{"X-Forwarded-Host": hostname})[0] == 401
            old_cookie = login()
            status, body, _ = request("workspaces", {"name": "Proxy artifact", "kind": "pentest"}, old_cookie)
            assert status == 201
            project = "workspaces/" + json.loads(body)["id"]
            status, body, _ = request(project + "/target", {"host": "example.org"}, old_cookie)
            assert status == 201
            target = json.loads(body)["id"]
            # Valid JSON large enough to exercise the route-specific proxy buffer.
            raw = json.dumps({"version": 1, "findings": [
                {"title": "Proxy artifact fixture", "description": "Recorded observation",
                 "evidence": "Fixture text"}]}).encode() + b" " * 40_000
            status, body, _ = request(project + "/artifacts/import",
                                      {"target": target, "format": "evidence",
                                       "content": b64encode(raw).decode()}, old_cookie)
            assert status == 201
            manifest = project + "/records/" + json.loads(body)["id"]
            manifest_before = request(manifest, cookie=old_cookie)[1]
            if baseline_chat:
                status, history, _ = request(f"conversations/{baseline_chat}", cookie=old_cookie)
                assert status == 200 and b"fixture-end" in history
            status, body, _ = request("conversations", {}, old_cookie)
            assert status == 201
            cid = json.loads(body)["id"]
            complete = submit(cid, "complete this turn", old_cookie)
            status, events, headers = request(f"messages/{complete}/events", cookie=old_cookie)
            assert status == 200 and headers["Content-Type"] == "text/event-stream"
            assert b"fixture-prefix" in events and b"fixture-end" in events and b"completed" in events
            interrupted = submit(cid, "interrupt this turn", old_cookie)
            with closing(connection()) as stream:
                stream.request("GET", f"/api/v1/messages/{interrupted}/events",
                               headers={"Host": hostname, "Cookie": old_cookie})
                assert b"fixture-prefix" in stream.getresponse().readline()
        service.send_signal(signal.SIGTERM)
        assert service.wait(timeout=7) == 0
    assert not origin_socket.exists()

    archive = tmp_path / "archive"
    restored = tmp_path / "restored"
    recovery("create", "--db", str(database), "--quiesced", "--output", str(archive))
    recovery("verify", str(archive))
    result = recovery("restore", str(archive), "--output", str(restored))
    assert result["revoked_sessions"] == 1
    select_release("previous")
    assert current.resolve() == releases / "previous"
    # Code rollback retains the live database path. Phase 13 requires its
    # legacy socket path and matching Nginx configuration.
    previous_socket = auth_path(database).parent / "proxy.sock" if legacy_release else origin_socket
    previous_proxy = nginx_command("previous", previous_socket)
    with child(app, env=env, cwd=tmp_path) as service:
        wait_ready(previous_socket.exists, service)
        with child(previous_proxy) as proxy:
            wait_ready(lambda: request("ready")[0] == 200, proxy)
            assert request(f"conversations/{cid}", cookie=login())[0] == 200
        service.send_signal(signal.SIGTERM)
        assert service.wait(timeout=7) == 0
    assert not previous_socket.exists()

    select_release("candidate")
    rollback_env = start_env(Path(result["conversation_database"]))
    rollback_env["PYTHONPATH"] = str(current / "source")
    with child(candidate_app, env=rollback_env, cwd=tmp_path) as service:
        wait_ready(origin_socket.exists, service)
        with child(nginx_args) as proxy:
            wait_ready(lambda: request("ready")[0] == 200, proxy)
            assert request("conversations", cookie=old_cookie)[0] == 401
            restored_cookie = login()
            status, body, _ = request(manifest, cookie=restored_cookie)
            assert status == 200 and body == manifest_before
            status, body, _ = request(f"conversations/{cid}", cookie=restored_cookie)
            assert status == 200
            messages = {row["id"]: row for row in json.loads(body)["messages"]}
            assert messages[complete]["state"] == "completed"
            assert messages[interrupted]["state"] == "interrupted"
            assert messages[interrupted]["text"] == "fixture-prefix"
    assert database.exists() and archive.is_dir() and restored.is_dir()
