"""Single-owner Linux local HTTP API and UI."""
import base64
import errno
import fcntl
import json
import logging
import os
import re
import socket
import socketserver
import signal
import stat
import threading
import sqlite3
import time
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from .auth import OwnerAuth, auth_path, private_directory, private_file, session_cookie, session_token
from app.core.config import unique_object, reject_constant
from .nexus_tools import mean_request
from .calculator import native_expression, roundtrip_expression
from .store import Store, Problem
from .engine import Engine
from .instructions import SKILLS
from .reasoning import DEFENSIVE_REVIEW_SKILLS, public_lookup_intent
from .knowledge import GUIDES
from . import capabilities, knowledge_packs, memory_ui, productivity
from .documents import LINE_MAPPED_CODE, MAX_TEXT
from .providers import configured_provider, configured_provider_options, ProviderRouter
from .routing import CLOUD_PROVIDERS, local_reply
from .operations import configure, event
from .security_workspaces import route as workspace_route

ASSETS=Path(__file__).resolve().parents[2]/"web/dist"
TYPES={"index.html":"text/html","style.css":"text/css","app.js":"text/javascript","live.js":"text/javascript","voice.js":"text/javascript","manrope.woff2":"font/woff2","hind-siliguri-400.woff2":"font/woff2",
       "hind-siliguri-500.woff2":"font/woff2","hind-siliguri-600.woff2":"font/woff2"}
ROOT="/api/v1/"
ID=r"[a-f0-9-]{36}"
MAX_CONNECTIONS = 48
MAX_REQUESTS = 24
MAX_STREAMS = 12
PAGE_SIZE = 100
MAX_UPLOAD_BODY = 4 * ((MAX_TEXT + 2) // 3) + 4096
REQUEST_SECONDS = 10
STREAM_SECONDS = 195
STREAM_DB_BUSY_SECONDS = 1
SHUTDOWN_SECONDS = 5

SAFE_SQLITE_MESSAGES = frozenset({
    "database is locked",
    "database table is locked",
    "database schema is locked",
    "database disk image is malformed",
    "database or disk is full",
    "disk I/O error",
    "unable to open database file",
    "attempt to write a readonly database",
})


def log_sqlite_error(exc):
    message = str(exc)
    if message not in SAFE_SQLITE_MESSAGES:
        message = "SQLite error details redacted"
    event("sqlite_error", "storage", level=logging.WARNING,
          reason=f"{type(exc).__name__}: {message}")


@dataclass(frozen=True)
class Limits:
    connections: int
    requests: int
    streams: int
    workers: int
    request_seconds: int
    stream_seconds: int

    @classmethod
    def load(cls):
        defaults = (
            ("MAX_CONNECTIONS", MAX_CONNECTIONS, 256),
            ("MAX_REQUESTS", MAX_REQUESTS, 128),
            ("MAX_STREAMS", MAX_STREAMS, 128),
            ("MAX_WORKERS", 8, 32),
            ("REQUEST_SECONDS", REQUEST_SECONDS, 60),
            ("STREAM_SECONDS", STREAM_SECONDS, 600),
        )
        values = []
        for name, default, ceiling in defaults:
            limit = int(os.environ.get("SORA_" + name, default))
            if not 1 <= limit <= ceiling:
                raise ValueError("Invalid resource limit")
            values.append(limit)
        limits = cls(*values)
        if limits.connections < limits.requests + limits.streams + 8:
            raise ValueError("Insufficient reserved HTTP capacity")
        return limits


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(self.server.limits.request_seconds)
        self.responded = False
        self.correlation = uuid.uuid4().hex
        self.status = None
    def log_message(self,*args):
        pass
    def log_error(self,*args):
        pass
    def headers_for(self,status,mime,size=None,cookie=None):
        self.responded = True
        self.status = status
        self.send_response(status)
        self.send_header("X-Request-ID", self.correlation)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if size is not None:
            self.send_header("Content-Length",str(size))
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
    def reply(self,status,obj,cookie=None):
        body=json.dumps(obj).encode()
        self.headers_for(status,"application/json",len(body),cookie)
        self.wfile.write(body)
    def version_string(self):
        return "SORA"

    def send_error(self, code, message=None, explain=None):
        # The standard handler can reflect the input that caused a parser error.
        self.close_connection = True
        try:
            self.reply(code, {"error": "invalid_http_request"})
        except (ConnectionError, socket.timeout):
            pass

    def check(self):
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        if (self.headers.defects or len(hosts) != 1 or len(origins) > 1
                or hosts[0] not in self.server.origins
                or (origins and origins[0] != self.server.origins[hosts[0]])):
            raise Problem(403, "invalid_origin")
        if self.command == "POST" and (
            not origins or self.headers.get_all("X-MY-Agent", []) != ["1"]
        ):
            raise Problem(403, "invalid_csrf")

    def token(self):
        cookies = self.headers.get_all("Cookie", [])
        return session_token(cookies[0], self.server.secure) if len(cookies) == 1 else None

    def authorize(self):
        if not self.server.auth.valid(self.token()):
            raise Problem(401, "authentication_required")

    def body(self, limit=32768):
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"
                or "Transfer-Encoding" in self.headers):
            raise Problem(415, "json_required")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            raise Problem(400, "invalid_json")
        # Compare the significant decimal digits before converting to int.
        length = lengths[0].lstrip("0")
        if not length or len(length) > len(str(limit)) or int(length) > limit:
            raise Problem(413, "request_size")
        size = int(length)
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError
            obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                             parse_constant=reject_constant)
            if type(obj) is not dict:
                raise ValueError
            return obj
        except (ValueError, TypeError, RecursionError):
            raise Problem(400, "invalid_json") from None

    def upload_knowledge(self, knowledge):
        obj = self.body(MAX_UPLOAD_BODY)
        name, content = obj.get("name"), obj.get("content")
        share = obj.get("share", False)
        if (set(obj) - {"name", "content", "approve", "share"}
                or type(name) is not str or not name.isprintable() or name in {".", ".."}
                or "/" in name or "\\" in name or len(name.encode("utf-8")) > 255
                or type(content) is not str or type(share) is not bool):
            raise Problem(400, "invalid_document")
        if obj.get("approve") is not True:
            raise Problem(400, "knowledge_approval_required")
        try:
            raw = base64.b64decode(content, validate=True)
            if len(raw) > MAX_TEXT:
                raise Problem(413, "document_size")
            ident = knowledge.ingest_upload(name, raw, approve=True, share=share)
        except (OSError, ValueError, RecursionError):
            raise Problem(400, "invalid_document") from None
        return self.reply(201, {"id": ident})

    def route(self):
        started = time.monotonic()
        self.check()
        if not self.path.startswith(ROOT):
            name=self.path[1:] or "index.html"
            if self.command!="GET" or name not in TYPES:
                raise Problem(404,"not_found")
            if TYPES[name] == "font/woff2":
                # Release bundles allow text assets only. Serve the vendored font bytes.
                data = base64.b64decode((ASSETS / (name + ".b64")).read_bytes())
            else:
                data = (ASSETS / name).read_bytes()
            self.headers_for(200,TYPES[name],len(data))
            self.wfile.write(data)
            return
        path, _, query = self.path[len(ROOT):].partition("?")
        if self.command == "GET" and path == "health" and not query:
            return self.reply(200, {"status": "ok", "version": 1})
        if (self.command == "GET" and path == "operations" and self.server.secure and not query
                and self.headers.get_all("X-SORA-Local-Metrics", []) == ["1"]):
            return self.reply(200, self.server.metrics())
        if self.command == "GET" and path == "ready" and not query:
            reason = self.server.readiness()
            return self.reply(503 if reason else 200,
                              {"status": "unavailable", "reason": reason} if reason else {"status": "ready"})
        if self.command == "POST" and path == "auth/login" and not query:
            obj = self.body()
            if set(obj) != {"password"}:
                raise Problem(401, "invalid_credentials")
            token = self.server.auth.login(obj["password"])
            return self.reply(200, {"authenticated": True}, session_cookie(token, self.server.secure))
        self.authorize()
        if path in {"memory/list", "memory/save", "memory/settings", "memory/remember", "memory/recall", "memory/delete"} and self.command == "POST" and not query:
            if self.server.secure:
                raise Problem(404, "not_found")
            return self.reply(200, memory_ui.handle(self.server.engine.memory, path, self.body(16384)))
        if (self.command == "POST" and not query and not self.server.secure
                and path in {"local-tasks/preview", "local-tasks/execute", "local-tasks/revoke"}):
            engine, token = self.server.engine, self.token()
            result = engine.local_approvals.handle(engine, path.split("/")[1], self.body(MAX_UPLOAD_BODY),
                                                   token, lambda: self.server.auth.valid(token))
            self.authorize()
            return self.reply(200, result)
        if path == "productivity/review" and self.command == "POST" and not query:
            return self.reply(200, productivity.review(self.server.engine, self.body(4096)))
        if path == "workspaces" or path.startswith("workspaces/"):
            return workspace_route(self, self.server.engine, path, query)
        if query and (self.command != "GET" or not (
            (path == "conversations" and re.fullmatch(r"offset=[0-9]{1,9}", query))
            or (re.fullmatch("conversations/(" + ID + ")", path)
                and re.fullmatch(r"before=[0-9]{1,19}", query))
        )):
            raise Problem(400, "invalid_page")
        page = int(query.partition("=")[2]) if query else None
        if page is not None and page > 2**63 - 1:
            raise Problem(400, "invalid_page")
        if self.command == "GET" and path == "auth/session":
            return self.reply(200, {"authenticated": True})
        if self.command == "POST" and path == "auth/logout":
            if self.body():
                raise Problem(400, "invalid_json")
            self.server.auth.revoke(self.token())
            return self.reply(200, {"authenticated": False}, session_cookie(None, self.server.secure))

        engine = self.server.engine
        store = engine.store
        if self.command=="GET":
            if path == "capabilities":
                return self.reply(200, capabilities.catalog(engine, local=not self.server.secure))
            if path == "public-intelligence":
                return self.reply(200, engine.public_intelligence.status())
            if path == "skills":
                skills = [
                    {key: item[key] for key in ("name", "description", "triggers", "version", "tools")}
                    | {"grounded": item.get("grounded", False),
                       "lesson_eligible": item["name"] in DEFENSIVE_REVIEW_SKILLS}
                    for item in SKILLS.discover()
                ]
                return self.reply(200, {"skills": skills, "inspection_enabled": engine.skill_journal is not None})
            if path == "kb/guides":
                return self.reply(200, list(GUIDES))
            if path == "kb/packs":
                return self.reply(200, list(knowledge_packs.catalog().values()))
            if match := re.fullmatch(r"kb/packs/([a-z0-9-]{1,56})", path):
                try:
                    entry, raw = knowledge_packs.load(match[1])
                    preview = raw.decode("utf-8")
                except (OSError, ValueError):
                    raise Problem(400, "knowledge_pack_unavailable") from None
                return self.reply(200, entry | {"preview": preview})
            if path=="kb":
                return self.reply(200, [
                    ({key: row[key] for key in ("id", "name", "share", "updated")}
                     | ({"lifecycle": row["lifecycle"], "version": row["version"],
                         "share": row["share"] if row["lifecycle"] == "current" else 0}
                        if "lifecycle" in row else {})
                     | ({"source_binding": row.get("source_binding")}
                        if row["source"].startswith("upload:")
                        and Path(row["name"]).suffix.lower() in LINE_MAPPED_CODE else {}))
                    for row in engine.knowledge.list()
                ])
            if path=="provider":
                with engine.lock:
                    status = engine.provider_status()
                return self.reply(200, status)
            if path=="conversations":
                return self.reply(200,store.list(limit=PAGE_SIZE, offset=page or 0))
            if m:=re.fullmatch("conversations/("+ID+")",path):
                return self.reply(200,store.chat(m[1], limit=PAGE_SIZE, before=page))
            if m:=re.fullmatch("messages/("+ID+")/events",path):
                return self.stream(m[1])
        else:
            if path == "public-intelligence/preview":
                obj = self.body(24576)
                text = obj.get("text")
                if obj.keys() != {"text"} or type(text) is not str or not 1 <= len(text) <= 4000:
                    raise Problem(400, "invalid_public_lookup")
                if local_reply(text) is not None:
                    return self.reply(200, {"status": "no_match", "local_only": True})
                return self.reply(200, engine.public_intelligence.preview(
                    public_lookup_intent(text), self.token()))
            if path == "public-intelligence/execute":
                return self.reply(200, engine.public_intelligence.execute_preview(
                    engine, self.body(1024), self.token(), self.authorize))
            if path == "public-intelligence":
                return self.reply(200, engine.public_intelligence.lookup(
                    engine, self.body(2048), self.authorize))
            if path=="kb/upload":
                return self.upload_knowledge(engine.knowledge)
            obj=self.body()
            if match := re.fullmatch(r"kb/packs/([a-z0-9-]{1,56})", path):
                if (obj.keys() != {"approve", "share", "replace", "sha256"} or obj["approve"] is not True
                        or type(obj["share"]) is not bool or type(obj["replace"]) is not bool
                        or type(obj["sha256"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", obj["sha256"])):
                    raise Problem(400, "invalid_knowledge_pack_approval")
                try:
                    ident = engine.knowledge.ingest_pack(match[1], approve=True, share=obj["share"],
                                                        replace=obj["replace"], expected_sha256=obj["sha256"])
                except (OSError, ValueError):
                    raise Problem(400, "knowledge_pack_import_rejected") from None
                return self.reply(200 if obj["replace"] else 201, {"id": ident})
            if path == "kb/sync":
                ids = obj.get("ids")
                if (type(ids) is not list or not 1 <= len(ids) <= 80 or
                        any(type(key) is not str or len(key) > 56 for key in ids) or
                        len(ids) != len(set(ids)) or
                        (set(obj) != {"ids"} and (set(obj) != {"ids", "snapshot", "approve"}
                                                 or obj["approve"] is not True or type(obj["snapshot"]) is not str))):
                    raise Problem(400, "invalid_knowledge_pack_approval")
                try:
                    result = engine.knowledge.sync_packs(ids, approve=obj.get("approve", False),
                                                         snapshot=obj.get("snapshot"))
                except (ValueError, OSError):
                    raise Problem(400, "knowledge_pack_import_rejected") from None
                return self.reply(200, result)
            if path == "kb/brief":
                if set(obj) == {"guide"} and type(obj["guide"]) is str and obj["guide"] in GUIDES:
                    return self.reply(200, engine.knowledge.guide(obj["guide"]))
                topics = obj.get("topics")
                if (set(obj) != {"topics"} or type(topics) is not list or not 2 <= len(topics) <= 4
                        or any(type(q) is not str or not q.strip() or len(q) > 300 for q in topics)):
                    raise Problem(400, "invalid_knowledge_query")
                return self.reply(200, engine.knowledge.brief(topics))
            if path=="kb/search":
                text, limit = obj.get("query"), obj.get("limit", 4)
                if (set(obj) - {"query", "limit"} or type(text) is not str
                        or not text.strip() or len(text) > 4000
                        or type(limit) is not int or not 1 <= limit <= 20):
                    raise Problem(400, "invalid_knowledge_query")
                rows = engine.knowledge.search(text, limit)
                return self.reply(200, [dict(row, citation=f"K{i}") for i, row in enumerate(rows, 1)])
            if m := re.fullmatch("kb/(" + ID + ")/source-binding", path):
                if set(obj) != {"approve", "binding", "expected"} or obj["approve"] is not True:
                    raise Problem(400, "knowledge_approval_required")
                try:
                    binding = engine.knowledge.bind_source(m[1], obj["binding"], obj["expected"], approve=True)
                except ValueError:
                    raise Problem(400, "source_binding_rejected") from None
                return self.reply(200, {"source_binding": binding})
            if m:=re.fullmatch("kb/("+ID+")/delete",path):
                if set(obj) != {"approve"} or obj["approve"] is not True:
                    raise Problem(400, "knowledge_approval_required")
                if not engine.knowledge.delete(m[1], approve=True):
                    raise Problem(404, "not_found")
                return self.reply(200, {"deleted": m[1]})
            if path == "provider/recommend":
                text, size, output = obj.get("text"), obj.get("context_bytes"), obj.get("output_tokens", 512)
                if (set(obj) - {"text", "context_bytes", "output_tokens"}
                        or type(text) is not str or not text.strip() or len(text) > 4000
                        or ("context_bytes" in obj and (type(size) is not int or not 1 <= size <= 131072))
                        or type(output) is not int or not 128 <= output <= 16384):
                    raise Problem(400, "invalid_provider_recommendation")
                try:
                    text.encode("utf-8")
                except UnicodeError:
                    raise Problem(400, "invalid_provider_recommendation") from None
                return self.reply(200, engine.recommend_provider(text.strip(), size, output))
            if path=="provider":
                name = obj.get("provider")
                if set(obj) != {"provider"} or type(name) is not str:
                    raise Problem(400, "invalid_provider_selection")
                with engine.lock:
                    previous, target = engine.router.select(name)
                    if target is None:
                        raise Problem(400, "provider_not_available")
                    if previous is not target:
                        event("provider_switched", "http", request_id=self.correlation,
                              from_profile=engine.router.profile(previous),
                              to_profile=engine.router.profile(target))
                    status = engine.provider_status()
                return self.reply(200, status)
            if path=="conversations" and not obj:
                return self.reply(201,store.create())
            if (m:=re.fullmatch("conversations/("+ID+")/delete",path)) and not obj:
                return self.reply(200,store.delete(m[1]))
            if (m:=re.fullmatch("conversations/("+ID+")/rename",path)) and set(obj)=={"title"}:
                return self.reply(200,store.rename(m[1],obj["title"], limit=PAGE_SIZE))
            if m:=re.fullmatch("conversations/("+ID+")/messages",path):
                with engine.lock:
                    active = engine.router.provider.name
                    local_only = obj.pop("local_only", False)
                    if type(local_only) is not bool:
                        raise Problem(400, "invalid_message")
                    if local_only and set(obj) != {"text", "request_id"}:
                        raise Problem(400, "invalid_message")
                    has_provider = "approved_provider" in obj
                    approved = obj.pop("approved_provider", None)
                    if has_provider and approved != active:
                        raise Problem(409, "provider_changed")
                    if not local_only and active in CLOUD_PROVIDERS:
                        if obj.pop("approved_context", None) is not True:
                            raise Problem(403, "context_approval_required")
                        if not has_provider:
                            raise Problem(403, "provider_approval_required")
                        if getattr(engine.router.provider, "paid_caps", None) is not None:
                            if "approved_model" not in obj:
                                raise Problem(403, "model_approval_required")
                            if obj.pop("approved_model") != engine.router.provider.model:
                                raise Problem(409, "provider_changed")
                            endpoint = getattr(engine.router.provider, "api_mode", None)
                            approved_endpoint = obj.pop("approved_endpoint", None)
                            if endpoint == "responses" and approved_endpoint is None:
                                raise Problem(403, "endpoint_approval_required")
                            if approved_endpoint is not None and approved_endpoint != endpoint:
                                raise Problem(409, "provider_changed")
                    text=obj.get("text")
                    request=obj.get("request_id")
                    tool_session_allowed = None
                    if type(text) is str and len(text) > 4000:
                        raise Problem(400, "message_exceeds_4000_characters")
                    if type(text) is str:
                        mean_roundtrip = mean_request(text, roundtrip=True) is not None
                        roundtrip = roundtrip_expression(text) is not None or mean_roundtrip
                        if roundtrip and obj.pop("approved_tool_roundtrip", None) is not True:
                            raise Problem(403, "tool_roundtrip_approval_required")
                        if (mean_roundtrip or mean_request(text) is not None) and obj.pop("approved_mean", None) is not True:
                            raise Problem(403, "mean_approval_required")
                        if roundtrip or native_expression(text) is not None or mean_request(text) is not None:
                            session_auth, session_token = self.server.auth, self.token()
                            tool_session_allowed = lambda: session_auth.valid(session_token)
                    if set(obj)!={"text","request_id"} or type(text)!=str or not text.strip() or type(request)!=str:
                        raise Problem(400,"invalid_message")
                    try:
                        text.encode("utf-8")
                        if str(uuid.UUID(request))!=request:
                            raise ValueError
                    except ValueError:
                        raise Problem(400,"invalid_message") from None
                    if local_only and local_reply(text) is None:
                        raise Problem(409, "local_only_unsupported")
                    if productivity.chat_selection(text)[0]:
                        raise Problem(409, "project_review_requires_local_route")
                    if public_lookup_intent(text):
                        raise Problem(409, "public_lookup_requires_preview")
                    mid = engine.submit(m[1], request, text, started, self.correlation,
                                        local_only=local_only, tool_session_allowed=tool_session_allowed)
                return self.reply(202, {"id": mid})
            if (m:=re.fullmatch("messages/("+ID+")/cancel",path)) and not obj:
                return self.reply(200,{"state":engine.cancel(m[1])})
        raise Problem(404,"not_found")
    def stream(self, mid):
        # Rollback-journal commits can briefly exclude readers. Let the SSE
        # read wait out the commit while keeping other database deadlines short.
        store = self.server.engine.store
        row = store.message(mid, timeout=STREAM_DB_BUSY_SECONDS)
        self.headers_for(200, "text/event-stream")
        offset = 0
        heartbeat = time.monotonic() + 1
        while True:
            self.authorize()
            delta = row["text"][offset:]
            if delta or row["state"] != "streaming":
                payload = json.dumps(dict(delta=delta, state=row["state"], error=row["error"]))
                self.wfile.write(("data: " + payload + "\n\n").encode())
                self.wfile.flush()
                offset = len(row["text"])
            elif time.monotonic() >= heartbeat:
                self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
                heartbeat = time.monotonic() + 1
            if row["state"] != "streaming":
                return
            time.sleep(.1)
            row = store.message(mid, timeout=STREAM_DB_BUSY_SECONDS)

    def do_GET(self):
        started = time.monotonic()
        # Use separate admission for control requests so normal and SSE
        # saturation leave capacity for health checks and cancellation.
        path = self.path.removeprefix(ROOT)
        if self.command == "GET" and path in ("health", "ready", "operations"):
            slots = self.server.health_slots
        elif self.command == "POST" and re.fullmatch(f"messages/{ID}/cancel", path):
            slots = self.server.cancel_slots
        elif self.command == "GET" and re.fullmatch(f"messages/{ID}/events", path):
            slots = self.server.stream_slots
        else:
            slots = self.server.request_slots
        reason = None
        acquired = slots.acquire(blocking=False)
        try:
            if not acquired:
                raise Problem(429, "http_capacity")
            if slots is self.server.stream_slots:
                self.server.set_stream_deadline(self.connection)
            self.route()
        except (ConnectionError, socket.timeout):
            reason = "client_disconnected"
        except Exception as exc:
            if isinstance(exc, Problem):
                status, reason = exc.status, exc.code
            elif isinstance(exc, sqlite3.Error):
                status, reason = 503, "storage_unavailable"
                log_sqlite_error(exc)
            else:
                status, reason = 500, "service_error"
            if not self.responded:
                try:
                    self.reply(status, {"error": reason})
                except (ConnectionError, socket.timeout):
                    pass
        finally:
            if acquired:
                slots.release()
            if reason or self.command == "POST":
                event("http_request", "http", request_id=self.correlation, reason=reason,
                      status=self.status, duration_ms=round((time.monotonic() - started) * 1000, 1))

    do_POST = do_GET


class ConversationServer(ThreadingHTTPServer):
    def __init__(self, address, handler):
        self.limits = Limits.load()
        self.connections = {}
        self.streams = set()
        self.started = time.monotonic()
        self.connection_lock = threading.Condition()
        self.request_slots = threading.BoundedSemaphore(self.limits.requests)
        self.stream_slots = threading.BoundedSemaphore(self.limits.streams)
        self.health_slots = threading.BoundedSemaphore(4)
        self.cancel_slots = threading.BoundedSemaphore(4)
        self.maintenance = None
        super().__init__(address, handler)

    def process_request(self, request, address):
        with self.connection_lock:
            if len(self.connections) >= self.limits.connections:
                self.shutdown_request(request)
                return
            self.connections[request] = time.monotonic() + self.limits.request_seconds
        try:
            super().process_request(request, address)
        except BaseException:
            self.release_connection(request)
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.release_connection(request)

    def release_connection(self, request):
        with self.connection_lock:
            self.connections.pop(request, None)
            self.streams.discard(request)
            self.connection_lock.notify_all()

    def set_stream_deadline(self, request):
        with self.connection_lock:
            self.streams.add(request)
            self.connections[request] = time.monotonic() + self.limits.stream_seconds

    def metrics(self):
        with self.connection_lock:
            requests = len(self.connections)
            streams = len(self.streams)
        with self.engine.lock:
            workers = len(self.engine.active)
        try:
            owner_state = "available" if self.auth.ready() else "unavailable"
        except (sqlite3.Error, OSError, ValueError, Problem):
            owner_state = "unavailable"
        return {"uptime_seconds": int(time.monotonic() - self.started),
                "active_connections": max(0, requests - 1), "active_streams": streams,
                "active_workers": workers, "owner_state": owner_state, "provider_state": self.engine.router.status()["state"]}

    @staticmethod
    def interrupt_connection(request):
        try:
            request.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def service_actions(self):
        now = time.monotonic()
        with self.connection_lock:
            for request, deadline in self.connections.items():
                if now >= deadline:
                    self.interrupt_connection(request)

    def serve_forever(self, poll_interval=.5):
        stopped = threading.Event()

        def reconcile():
            while not stopped.wait(.25):
                self.engine.recover()

        self.maintenance = threading.Thread(target=reconcile, daemon=True, name="sora-storage-recovery")
        self.maintenance.start()
        try:
            super().serve_forever(poll_interval)
        finally:
            stopped.set()

    def handle_error(self, request, address):
        event("http_handler_failed", "http", level=logging.ERROR)

    def readiness(self):
        reason = self.engine.readiness(inference=False)
        if reason:
            return reason
        try:
            if not self.auth.ready():
                return "owner_unavailable"
            self.engine.store.ready()
        except sqlite3.Error as exc:
            log_sqlite_error(exc)
            return "storage_unavailable"
        except (OSError, ValueError, Problem):
            return "storage_unavailable"
        # Service readiness covers the local owner and state, not inference.
        return self.engine.readiness(inference=False)

    def drain_connections(self, deadline):
        with self.connection_lock:
            self.connection_lock.wait_for(lambda: not self.connections,
                                          timeout=min(.3, max(0, deadline - time.monotonic())))
            for request in self.connections:
                self.interrupt_connection(request)
            return self.connection_lock.wait_for(lambda: not self.connections,
                                                timeout=max(0, deadline - time.monotonic()))


class ProxyServer(ConversationServer):
    """The TLS proxy reaches the origin only through an owner-private Unix socket."""
    address_family = socket.AF_UNIX

    def server_bind(self):
        path = Path(self.server_address)
        try:
            existing = path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                raise ValueError("Unsafe proxy socket")
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(.2)
                try:
                    probe.connect(str(path))
                except OSError as exc:
                    if exc.errno != errno.ECONNREFUSED:
                        raise
                else:
                    raise OSError(errno.EADDRINUSE, "Proxy listener already running")
            current = path.lstat()
            if (current.st_dev, current.st_ino) != (existing.st_dev, existing.st_ino):
                raise OSError(errno.EADDRINUSE, "Proxy socket changed")
            path.unlink()
        socketserver.TCPServer.server_bind(self)
        self.server_name = "localhost"
        self.server_port = 0
        self.bound_socket = path
        identity = path.lstat()
        self.socket_identity = (identity.st_dev, identity.st_ino)
        os.chmod(path, 0o600)

    def server_close(self):
        super().server_close()
        if hasattr(self, "bound_socket"):
            try:
                identity = self.bound_socket.lstat()
                if (identity.st_dev, identity.st_ino) == self.socket_identity:
                    self.bound_socket.unlink()
            except FileNotFoundError:
                pass


def exclusive_lock(path):
    descriptor = os.open(path, os.O_CREAT | os.O_APPEND | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    lock = os.fdopen(descriptor, "a")
    try:
        private_file(Path(path))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        lock.close()
        raise
    return lock


def parse_https_origin(value):
    origin = urlsplit(value)
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.password is not None or value != f"https://{origin.netloc}"
            or not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]+)?", origin.netloc)
            or origin.port == 443):
        raise ValueError("Expected a canonical HTTPS origin")
    return origin


def make_server(path, provider, port=8001, *, https_origin=None, proxy_socket=None, provider_options=()):
    if proxy_socket is not None and https_origin is None:
        raise ValueError("A proxy socket requires an HTTPS origin")
    path = Path(path).expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    auth = OwnerAuth(auth_path(path))
    lock = exclusive_lock(str(path) + ".lock")
    proxy_lock = None
    server = None
    try:
        if https_origin is not None:
            origin = parse_https_origin(https_origin)
            socket_path = Path(proxy_socket) if proxy_socket is not None else auth.path.parent / "proxy.sock"
            if proxy_socket is not None and (not socket_path.is_absolute()
                    or ".." in socket_path.parts or socket_path.suffix != ".sock"):
                raise ValueError("Expected an absolute proxy socket path ending in .sock")
            private_directory(socket_path.parent)
            proxy_lock = exclusive_lock(socket_path.with_suffix(".lock"))
            server = ProxyServer(str(socket_path), Handler)
            server.origins = {origin.netloc: https_origin}
        else:
            server = ConversationServer(("127.0.0.1", port), Handler)
            hosts = (f"127.0.0.1:{server.server_port}", f"localhost:{server.server_port}")
            server.origins = {host: f"http://{host}" for host in hosts}
        server.auth = auth
        server.secure = https_origin is not None
        server.engine = Engine(Store(path), ProviderRouter(provider, provider_options), max_workers=server.limits.workers,
                               local_memory_capture=not server.secure)
        server.db_lock = lock
        server.proxy_lock = proxy_lock
        return server
    except BaseException:
        try:
            if server is not None:
                server.server_close()
        finally:
            if proxy_lock is not None:
                proxy_lock.close()
            lock.close()
        raise


def serve(server):
    stopped = threading.Event()

    def run():
        try:
            server.serve_forever(poll_interval=.1)
        except Exception:
            event("listener_failed", "lifecycle", level=logging.ERROR)
        finally:
            stopped.set()

    # Signal handlers run on the main thread. Assign only here so repeated
    # signals cannot interrupt cleanup or contend with an Event's internal lock.
    stopping = False

    def request_stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    listener = threading.Thread(target=run, daemon=True, name="sora-http")
    listener.start()
    event("service_started", "lifecycle", reason="proxy" if server.secure else "loopback")
    while not stopping and not stopped.wait(.1):
        pass

    deadline = time.monotonic() + SHUTDOWN_SECONDS
    # Even a wedged filesystem or log sink must not make SIGTERM unbounded.
    # At forced process exit the OS releases locks after all writers stop.
    watchdog = threading.Timer(SHUTDOWN_SECONDS, os._exit, args=(1,))
    watchdog.daemon = True
    watchdog.start()
    drained = False
    try:
        event("shutdown_started", "lifecycle")
        server.engine.begin_shutdown()
        server.shutdown()
        listener.join(max(0, deadline - time.monotonic()))
        try:
            server.server_close()
        except OSError:
            event("socket_cleanup_failed", "lifecycle", level=logging.ERROR)
        workers_done = server.engine.shutdown(timeout=max(0, deadline - time.monotonic() - .7))
        requests_done = server.drain_connections(deadline - .3)
        if server.maintenance is not None:
            server.maintenance.join(max(0, deadline - time.monotonic() - .3))
        drained = (workers_done and requests_done and not listener.is_alive()
                   and (server.maintenance is None or not server.maintenance.is_alive()))
        if not drained:
            event("shutdown_deadline", "lifecycle", level=logging.ERROR)
            return 1
        while server.engine.pending and time.monotonic() < deadline - .4:
            server.engine.recover()
            if server.engine.pending:
                time.sleep(.05)
        pending = bool(server.engine.pending)
        event("shutdown_finished", "lifecycle", level=logging.ERROR if pending else logging.INFO,
              reason="storage_recovery_pending" if pending else "drained")
        return int(pending or not stopping)
    finally:
        if not drained:
            os._exit(1)
        if server.proxy_lock is not None:
            server.proxy_lock.close()
        server.db_lock.close()
        watchdog.cancel()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    configure()
    os.umask(0o077)
    stage = "configuration"
    try:
        provider = configured_provider()
        path = Path(os.environ.get("MY_AGENT_DB", Path.home()/".local/share/my-agent/conversations.sqlite3")).expanduser()
        stage = "state_permissions"
        private_directory(path.parent)
        for state_file in (path, Path(str(path) + ".lock")):
            if state_file.exists() or state_file.is_symlink():
                private_file(state_file)
        stage = "listener_or_database"
        port = int(os.environ.get("SORA_PORT", "8001"))
        server = make_server(path, provider, port=port, https_origin=os.environ.get("SORA_HTTPS_ORIGIN"),
                             proxy_socket=os.environ.get("SORA_PROXY_SOCKET"),
                             provider_options=configured_provider_options(provider))
    except (ValueError, OSError, RuntimeError, sqlite3.Error, TypeError):
        event("startup_failed", "lifecycle", level=logging.ERROR, reason=stage)
        raise SystemExit(1) from None
    raise SystemExit(serve(server))


if __name__=="__main__":
    main()
