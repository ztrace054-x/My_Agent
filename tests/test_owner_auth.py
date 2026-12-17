import base64
import http.client
import json
import os
import socket
import sqlite3
import threading
import uuid
from urllib.parse import urlsplit

import pytest

from app.conversation.auth import OwnerAuth, auth_path, initialize
from app.conversation.documents import MAX_TEXT
from app.conversation.server import make_server

PASSWORD = "synthetic owner password only"


class GeminiFixture:
    name = "Gemini"
    model = "fixture"
    configured = True
    demo = False
    timeout = 2
    calls = 0

    def stream(self, messages, control):
        self.calls += 1
        yield "synthetic response"


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


@pytest.fixture
def service(tmp_path):
    servers = []

    def start(origin=None, initialized=True, *, provider=None, options=()):
        path = tmp_path / "chat.sqlite3"
        if initialized:
            initialize(auth_path(path), PASSWORD)
        provider = GeminiFixture() if provider is None else provider
        server = make_server(path, provider, 0, https_origin=origin, provider_options=options)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02})
        worker.start()
        servers.append((server, worker))
        origin = origin or f"http://127.0.0.1:{server.server_port}"

        def request(method, route, body=None, cookie=None, headers=None):
            connection = (UnixConnection(server.server_address) if server.secure
                          else http.client.HTTPConnection(*server.server_address, timeout=5))
            fields = {"Host": urlsplit(origin).netloc, "Origin": origin,
                      "Content-Type": "application/json", "X-MY-Agent": "1"}
            if cookie:
                fields["Cookie"] = cookie.split(";", 1)[0]
            fields.update(headers or {})
            try:
                connection.request(method, "/api/v1/" + route,
                                   None if body is None else json.dumps(body), fields)
                response = connection.getresponse()
                data = response.read()
                return response.status, response.getheader("Set-Cookie"), data
            finally:
                connection.close()

        return server, provider, request
    yield start
    for server, worker in reversed(servers):
        server.shutdown()
        worker.join()
        server.server_close()
        server.db_lock.close()


def test_knowledge_http_lifecycle(service):
    server, provider, req = service()
    excerpt = "The orchid cache expires after 17 minutes."
    raw = f"# Recovery\n{excerpt}\n".encode() + b" " * 35000
    upload = {"name": "orchid.md", "content": base64.b64encode(raw).decode(), "approve": True}
    search = {"query": "orchid cache"}
    for method, route, body in (
        ("GET", "kb", None), ("POST", "kb/upload", upload), ("POST", "kb/search", search),
        ("POST", f"kb/{uuid.uuid4()}/delete", {"approve": True}),
    ):
        assert req(method, route, body)[0] == 401

    status, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    assert status == 200
    assert req("POST", "kb/upload", upload, cookie, {"X-MY-Agent": "0"})[0] == 403
    assert req("POST", "kb/upload", dict(upload, approve=1), cookie)[0] == 400
    assert req("POST", "kb/upload", dict(upload, name="../orchid.md"), cookie)[0] == 400
    oversized = base64.b64encode(b"x" * (MAX_TEXT + 1)).decode()
    assert req("POST", "kb/upload", dict(upload, content=oversized), cookie)[0] == 413
    assert json.loads(req("GET", "kb", cookie=cookie)[2]) == []
    status, _, data = req("POST", "kb/upload", upload, cookie)
    assert status == 201
    ident = json.loads(data)["id"]
    assert req("POST", "kb/upload", upload, cookie)[0] == 400
    status, _, data = req("GET", "kb", cookie=cookie)
    assert status == 200
    row, = json.loads(data)
    assert row == {"id": ident, "name": "orchid.md", "share": 0, "updated": row["updated"]}

    assert req("POST", "kb/search", dict(search, limit=21), cookie)[0] == 400
    status, _, data = req("POST", "kb/search", search, cookie)
    assert status == 200
    match, = json.loads(data)
    assert (match["citation"], match["document"], match["name"], match["heading"], match["body"]) == (
        "K1", ident, "orchid.md", "Recovery", excerpt)
    assert server.engine.knowledge.context(search["query"]) == "[]"
    assert provider.calls == 0

    route = f"kb/{ident}/delete"
    assert req("POST", route, {}, cookie)[0] == 400
    status, _, data = req("POST", route, {"approve": True}, cookie)
    assert status == 200 and json.loads(data) == {"deleted": ident}
    assert req("POST", route, {"approve": True}, cookie)[0] == 404
    assert json.loads(req("GET", "kb", cookie=cookie)[2]) == []
    assert json.loads(req("POST", "kb/search", search, cookie)[2]) == []


def test_owner_provider_switch(service, caplog, monkeypatch):
    initial = GeminiFixture()
    initial.name = "Local fixture"
    groq = GeminiFixture()
    groq.name, groq.model = "GroqCloud", "openai/gpt-oss-120b"
    gemini = GeminiFixture()
    gemini.configured = False
    server, _, req = service(provider=initial, options=(gemini, groq))
    engine = server.engine
    target = {"provider": groq.name}
    assert req("GET", "provider")[0] == 401
    assert req("POST", "provider", target)[0] == 401
    status, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    assert status == 200
    available = [{"provider": groq.name, "model": groq.model}]
    status, _, data = req("GET", "provider", cookie=cookie)
    assert status == 200
    assert json.loads(data) == {"provider": initial.name, "model": initial.model,
                                "state": "DISCONNECTED", "available": available, "vision_available": False}
    assert req("POST", "provider", target, cookie, {"X-MY-Agent": "0"})[0] == 403
    assert req("POST", "provider", {"provider": gemini.name}, cookie)[0] == 400
    assert engine.router.provider is initial

    cid = engine.store.create()["id"]
    route = f"conversations/{cid}/messages"
    request_id = str(uuid.uuid4())
    queued, release = threading.Event(), threading.Event()
    run = engine.run

    def hold_first(cid, request, *args):
        if request == request_id:
            queued.set()
            release.wait(5)
        return run(cid, request, *args)

    monkeypatch.setattr(engine, "run", hold_first)
    caplog.set_level("INFO", logger="sora.operations")
    try:
        status, _, data = req("POST", route, {"text": "First question", "request_id": request_id}, cookie)
        assert status == 202 and queued.wait(2)
        first = json.loads(data)["id"]
        status, _, data = req("POST", "provider", target, cookie)
        assert status == 200
        assert json.loads(data) == {**available[0], "state": "DISCONNECTED", "available": available,
                                    "vision_available": False}
    finally:
        release.set()

    assert b"synthetic response" in req("GET", f"messages/{first}/events", cookie=cookie)[2]
    assert (initial.calls, groq.calls) == (1, 0)
    assert engine.store.message(first)["provider"] == initial.name
    assert engine.router.status()["state"] == "DISCONNECTED"

    turn = {"text": "Second question", "request_id": str(uuid.uuid4())}
    assert req("POST", route, turn, cookie)[0] == 403
    status, _, data = req("POST", route, dict(turn, approved_context=True, approved_provider=initial.name), cookie)
    assert status == 409 and json.loads(data) == {"error": "provider_changed"}
    status, _, data = req("POST", route, dict(turn, approved_context=True, approved_provider=groq.name), cookie)
    assert status == 202
    second = json.loads(data)["id"]
    assert b"synthetic response" in req("GET", f"messages/{second}/events", cookie=cookie)[2]
    assert (initial.calls, groq.calls) == (1, 1)
    assert engine.store.message(second)["model"] == groq.model

    switches = [json.loads(record.message) for record in caplog.records if '"event":"provider_switched"' in record.message]
    audit, = switches
    assert audit["timestamp"]
    assert audit["from"] == {"provider": initial.name, "model": initial.model}
    assert audit["to"] == available[0]


def test_central_gate_and_provider(service):
    server, provider, req = service()
    assert req("GET", "health")[0] == 200
    cid = server.engine.store.create()["id"]
    turn = {"text": "Evidence report", "request_id": str(uuid.uuid4()), "approved_context": True,
            "approved_provider": provider.name}
    message = "conversations/" + cid + "/messages"
    for route in ("provider", "conversations", "conversations/" + cid,
                  "messages/" + str(uuid.uuid4()) + "/events", "memory", "knowledge", "evidence"):
        assert req("GET", route)[0] == 401
    assert req("POST", message, turn)[0] == 401
    assert req("POST", message, turn, "sora_session=" + "x" * 43)[0] == 401
    assert req("POST", "auth/login", {"password": "wrong"})[0] == 401
    assert provider.calls == 0
    assert server.engine.store.chat(cid)["messages"] == []
    status, cookie, data = req("POST", "auth/login", {"password": PASSWORD})
    assert status == 200 and json.loads(data) == {"authenticated": True}
    with server.auth.connect() as db:
        assert db.execute("SELECT length(salt), length(verifier) FROM owner").fetchone() == (32, 64)
        assert db.execute("SELECT length(digest) FROM sessions").fetchone() == (32,)
    assert PASSWORD.encode() not in server.auth.path.read_bytes()
    assert cookie.split(";", 1)[0].split("=", 1)[1].encode() not in server.auth.path.read_bytes()
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "; Secure" not in cookie
    for route in ("memory", "knowledge", "evidence"):
        assert req("GET", route, cookie=cookie)[0] == 404  # No dedicated HTTP surface.
    assert req("GET", "conversations", cookie=cookie)[0] == 200
    assert req("GET", "provider", cookie=cookie)[0] == 200
    status, _, data = req("POST", message, turn, cookie)
    assert status == 202
    mid = json.loads(data)["id"]
    assert b"synthetic response" in req("GET", f"messages/{mid}/events", cookie=cookie)[2]
    assert req("POST", message, turn, cookie)[0] == 202
    assert provider.calls == 1


def test_rotation_logout_revocation_and_expiry(service):
    server, _, req = service()
    login = lambda: req("POST", "auth/login", {"password": PASSWORD})[1]
    first, second = login(), login()
    assert first != second
    assert req("GET", "auth/session", cookie=first)[0] == 401
    assert req("GET", "auth/session", cookie=second)[0] == 200
    status, clear, _ = req("POST", "auth/logout", {}, second)
    assert status == 200 and "Max-Age=0" in clear
    assert req("GET", "auth/session", cookie=second)[0] == 401
    third = login()
    OwnerAuth(server.auth.path).revoke()
    assert req("GET", "auth/session", cookie=third)[0] == 401
    fourth = login()
    with server.auth.connect() as db:
        db.execute("UPDATE sessions SET expires=0")
    assert req("GET", "auth/session", cookie=fourth)[0] == 401


def test_bootstrap_and_rate_limit(service):
    server, provider, req = service(initialized=False)
    assert req("POST", "auth/login", {"password": PASSWORD})[0] == 503
    assert req("GET", "conversations")[0] == 401
    initialize(server.auth.path, PASSWORD)
    assert os.stat(server.auth.path).st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        initialize(server.auth.path, PASSWORD)
    assert req("POST", "auth/login", {})[0] == 401
    for _ in range(5):
        assert req("POST", "auth/login", {"password": "wrong"})[0] == 401
    assert req("POST", "auth/login", {"password": PASSWORD})[0] == 429
    assert provider.calls == 0
    with server.auth.connect() as db:
        db.execute("UPDATE failures SET at=0")
    assert req("POST", "auth/login", {"password": PASSWORD})[0] == 200


def test_host_csrf_and_forwarded_headers(service):
    _, _, req = service()
    login = {"password": PASSWORD}
    assert req("POST", "auth/login", login, headers={"Origin": "https://wrong.invalid"})[0] == 403
    assert req("POST", "auth/login", login, headers={"X-MY-Agent": ""})[0] == 403
    assert req("GET", "health", headers={"Host": "wrong.invalid", "X-Forwarded-Host": "localhost"})[0] == 403
    _, cookie, _ = req("POST", "auth/login", login, headers={"X-Forwarded-Proto": "https"})
    assert "; Secure" not in cookie
    assert req("POST", "conversations", {}, cookie, {"Origin": "https://wrong.invalid"})[0] == 403


def test_https_socket_and_cookie(service):
    server, _, req = service("https://sora.test")
    assert server.socket.family == socket.AF_UNIX
    assert os.stat(server.server_address).st_mode & 0o777 == 0o600
    assert req("GET", "health", headers={"Host": "elsewhere.test", "X-Forwarded-Host": "sora.test"})[0] == 403
    status, cookie, _ = req("POST", "auth/login", {"password": PASSWORD},
                            headers={"X-Forwarded-Proto": "http", "X-Forwarded-For": "192.0.2.1"})
    assert status == 200
    assert cookie.startswith("__Host-sora_session=") and "; Secure" in cookie
    assert "Domain=" not in cookie and "Path=/" in cookie
    assert req("GET", "auth/session", cookie=cookie)[0] == 200


def test_invalid_origin_and_corrupt_auth_database(tmp_path):
    path = tmp_path / "chat.sqlite3"
    with pytest.raises(ValueError):
        make_server(path, GeminiFixture(), 0, https_origin="http://wrong.test")
    initialize(auth_path(path), PASSWORD)
    auth_path(path).write_text("invalid sqlite fixture")
    with pytest.raises(sqlite3.DatabaseError):
        make_server(path, GeminiFixture(), 0)


def test_source_association_owner_approval_without_sharing_change(service):
    server, provider, req = service()
    status, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    assert status == 200
    code = b"def exported(n):\n    return n\n"
    upload = {"name": "script.py", "content": base64.b64encode(code).decode(), "approve": True}
    status, _, data = req("POST", "kb/upload", upload, cookie)
    assert status == 201
    ident = json.loads(data)["id"]
    route = f"kb/{ident}/source-binding"
    binding = {"project": "testing", "edition": "v1", "path": "src/library.py"}
    body = {"approve": True, "binding": binding, "expected": None}
    assert req("POST", route, body)[0] == 401
    assert req("POST", route, body, cookie, {"Origin": "https://wrong.example"})[0] == 403
    assert req("POST", route, body | {"approve": False}, cookie)[0] == 400
    assert req("POST", route, body | {"share": True}, cookie)[0] == 400
    status, _, data = req("POST", route, body, cookie)
    assert status == 200
    saved = json.loads(data)["source_binding"]
    assert {k:saved[k] for k in binding} == binding
    row, = json.loads(req("GET", "kb", cookie=cookie)[2])
    assert row["share"] == 0 and row["source_binding"] == saved
    assert req("POST", route, body | {"binding": None}, cookie)[0] == 400
    assert req("POST", route, body | {"expected": saved["revision"], "binding": None}, cookie)[0] == 200
    assert json.loads(req("GET", "kb", cookie=cookie)[2])[0]["source_binding"] is None
    assert provider.calls == 0
