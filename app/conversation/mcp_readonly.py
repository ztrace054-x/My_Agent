"""Owner-approved MCP 2025-11-25 resource operations; never an agent tool."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http import client
from ipaddress import IPv4Address
import json
import os
import re
import select
import threading
from typing import TypedDict
from urllib.parse import urlsplit
from uuid import UUID

from app.core.config import reject_constant, unique_object
from app.security.redaction import MASK, redact_evidence
from .artifact_adapters import SECRET_LINE
from .evidence import FORMATTING
from .knowledge import SECRET
from .operations import event
from .providers import PhaseDeadline, ProviderFailure, connect_tls
from .store import Problem
from .tool_policy import ToolPolicy

VERSION = "2025-11-25"
TIMEOUT = 5
MAX_WIRE = 32_768
MAX_TEXT = 8192
MAX_RESULTS = 32
MAX_POSTS = 3
METHODS = {"initialize", "notifications/initialized", "resources/list", "resources/read"}
MAX_REQUEST = 4096
MIME_TYPES = {"text/plain", "text/markdown", "application/json"}
HOST = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}"
ENDPOINT = re.compile(r"https://(" + HOST + r")(/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)")
RESOURCE = re.compile(r"(?:urn:[A-Za-z0-9][A-Za-z0-9:_./-]{0,250}|https://" + HOST
                      + r"/[A-Za-z0-9_./-]{1,180})")
ALIAS = re.compile(r"[a-z][a-z0-9-]{0,31}")


class DiscoverApproval(TypedDict):
    approve: bool
    server: str
    snapshot: str


class ReadApproval(DiscoverApproval):
    uri: str


POLICY = ToolPolicy(("discover", "read"))


@dataclass(frozen=True)
class Server:
    name: str
    workspace: str
    endpoint: str
    address: str
    resources: tuple[str, ...]

    @property
    def snapshot(self):
        parts = (VERSION, self.workspace, self.name, self.endpoint, self.address, self.resources)
        return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()

    def descriptor(self):
        return {"server": self.name, "endpoint": self.endpoint, "ipv4": self.address,
                "resources": self.resources, "snapshot": self.snapshot}


def load_servers():
    if os.getenv("SORA_MCP_ENABLED") != "yes":
        return ()
    raw = os.getenv("SORA_MCP_SERVERS", "[]")
    try:
        if len(raw) > 12_288:
            raise ValueError
        rows = json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)
        if type(rows) is not list or len(rows) > 8:
            raise ValueError
        servers, used = [], set()
        for row in rows:
            if (type(row) is not dict
                    or row.keys() != {"approve", "name", "workspace", "endpoint", "ipv4", "resources"}
                    or row["approve"] is not True):
                raise ValueError
            name, workspace, endpoint, ip, resources = (
                row[key] for key in ("name", "workspace", "endpoint", "ipv4", "resources"))
            if (any(type(value) is not str for value in (name, workspace, endpoint, ip))
                    or not ALIAS.fullmatch(name) or str(UUID(workspace)) != workspace
                    or len(endpoint) > 360 or not ENDPOINT.fullmatch(endpoint)
                    or SECRET.search(endpoint) or (workspace, name) in used
                    or type(resources) is not list or len(resources) > 16
                    or any(type(uri) is not str or len(uri) > 360 or not RESOURCE.fullmatch(uri)
                           or SECRET.search(uri) for uri in resources)
                    or len(set(resources)) != len(resources)):
                raise ValueError
            address = IPv4Address(ip)
            if (str(address) != ip or not address.is_global or address.is_multicast
                    or address.is_private or address.is_reserved or address.is_loopback
                    or address.is_link_local or address.is_unspecified):
                raise ValueError
            used.add((workspace, name))
            servers.append(Server(name, workspace, endpoint, ip, tuple(resources)))
        return tuple(servers)
    except (ValueError, TypeError, RecursionError):
        raise ValueError("invalid_mcp_configuration") from None


@dataclass(frozen=True)
class Approval:
    server: Server
    workspace: str
    action: str
    snapshot: str
    uri: str | None

    def permits(self, owner_id, tool, operation_id):
        return (owner_id == "owner" and self.workspace == self.server.workspace
                and self.action == tool and self.server.snapshot == self.snapshot == operation_id
                and (self.uri is None if tool == "discover" else self.uri in self.server.resources))


class ProtocolError(Exception):
    pass


def object_payload(data):
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                           parse_constant=reject_constant)
        if type(value) is not dict:
            raise ValueError
        return value
    except (ValueError, RecursionError):
        raise ProtocolError from None


def rpc_result(response, ident):
    if (response.get("jsonrpc") != "2.0" or type(response.get("id")) is not int
            or response["id"] != ident or response.keys() != {"jsonrpc", "id", "result"}
            or type(response["result"]) is not dict):
        raise ProtocolError
    return response["result"]


def read_sse(response, control, ident):
    remaining = MAX_WIRE
    data = []
    while remaining > 0:
        control.check()
        line = response.readline(remaining + 1)
        remaining -= len(line)
        if not line or remaining < 0:
            break
        line = line.rstrip(b"\r\n")
        if not line:
            if any(data):
                # One matching response only. Server requests, wrong IDs and
                # error bodies are rejected; no reply, reconnect or resumption.
                return rpc_result(object_payload(b"\n".join(data)), ident)
            data.clear()
        elif line == b"data" or line.startswith(b"data:"):
            value = line.partition(b":")[2]
            data.append(value[1:] if value.startswith(b" ") else value)
    raise ProtocolError


class Session:
    """One operation, at most three posts; no MCP session IDs or background stream."""
    def __init__(self, server, control):
        self.server, self.control = server, control
        self.posts = 0

    def exchange(self, method, params=None, *, notify=False):
        if (self.posts >= MAX_POSTS or method not in METHODS
                or notify != (method == "notifications/initialized")):
            raise ProtocolError
        self.posts += 1
        message = {"jsonrpc": "2.0", "method": method}
        if not notify:
            message["id"] = self.posts
        if params is not None:
            message["params"] = params
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
                   "Connection": "close"}
        if method != "initialize":
            headers["MCP-Protocol-Version"] = VERSION

        self.control.check()
        url = urlsplit(self.server.endpoint)
        conn = client.HTTPSConnection(url.hostname, 443, timeout=self.control.remaining())
        # Use only the operator-reviewed address. Certificate and SNI still
        # bind to the approved hostname, not to the IP or a response header.
        def connect(_address, timeout, source_address=None):
            return self.control.connect((self.server.address, 443), timeout, source_address,
                                        address_allowed=lambda addr: addr == (self.server.address, 443))

        conn._create_connection = connect
        watchdog = PhaseDeadline(self.control)
        watchdog.set("mcp_exchange", self.control.remaining())
        try:
            connect_tls(conn, self.control)
            self.control.check()
            conn.request("POST", url.path, json.dumps(message, separators=(",", ":")), headers)
            with conn.getresponse() as response:
                if (response.getheader("MCP-Session-Id") is not None
                        or response.getheader("Content-Encoding", "identity") != "identity"
                        or len(response.headers.get_all("Content-Type", [])) > 1):
                    raise ProtocolError
                if notify:
                    if response.status != 202 or response.read(1):
                        raise ProtocolError
                    self.control.check()
                    return None
                if response.status != 200:
                    raise ProtocolError
                media = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
                if media == "application/json":
                    raw = response.read(MAX_WIRE + 1)
                    if len(raw) > MAX_WIRE:
                        raise ProtocolError
                    result = rpc_result(object_payload(raw), self.posts)
                elif media == "text/event-stream":
                    result = read_sse(response, self.control, self.posts)
                else:
                    raise ProtocolError
                self.control.check()
                return result
        finally:
            try:
                conn.close()
            finally:
                watchdog.close()


def capabilities(result):
    version, caps, info = (result.get(key) for key in ("protocolVersion", "capabilities", "serverInfo"))
    if (version != VERSION or type(caps) is not dict or type(info) is not dict
            or any(type(info.get(key)) is not str or not 0 < len(info[key]) <= 200
                   for key in ("name", "version"))
            or any(type(caps[key]) is not dict
                   for key in ("resources", "tools", "prompts") if key in caps)):
        raise ProtocolError
    # Do not expose names, instructions, descriptions, prompts or tool schemas.
    return {name: name in caps for name in ("resources", "tools", "prompts")}


def listed(result, allowed):
    rows, cursor = result.get("resources"), result.get("nextCursor")
    if (type(rows) is not list or len(rows) > MAX_RESULTS
            or ("nextCursor" in result and (type(cursor) is not str or not 0 < len(cursor) <= 1024))):
        raise ProtocolError
    seen = set()
    for row in rows:
        if (type(row) is not dict or type(row.get("uri")) is not str or not 0 < len(row["uri"]) <= 1024
                or type(row.get("name")) is not str or not 0 < len(row["name"]) <= 200
                or row["uri"] in seen):
            raise ProtocolError
        seen.add(row["uri"])
    # Preserve approved entries only. A server cannot grant read permission.
    return {"resources": [uri for uri in allowed if uri in seen], "has_more": cursor is not None}


def content(result, exact_uri):
    rows = result.get("contents")
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise ProtocolError
    row = rows[0]
    media = row.get("mimeType", "text/plain")
    text = row.get("text")
    if (row.get("uri") != exact_uri or "blob" in row or type(media) is not str or media not in MIME_TYPES
            or type(text) is not str or len(text.encode("utf-8")) > MAX_TEXT):
        raise ProtocolError
    text = text.translate(FORMATTING)
    if any(not c.isprintable() and c not in "\n\r\t" for c in text):
        raise ProtocolError
    text = redact_evidence(SECRET_LINE.sub(MASK, text))
    if SECRET.search(text):
        raise ProtocolError
    # No evaluation, HTML rendering, indexing, or context injection.
    return {"uri": exact_uri, "mime_type": media, "text": text, "trusted": False}


def request(approval, control):
    session = Session(approval.server, control)
    caps = capabilities(session.exchange("initialize", {
        "protocolVersion": VERSION, "capabilities": {},
        "clientInfo": {"name": "SORA", "version": "1"},
    }))
    session.exchange("notifications/initialized", notify=True)
    if not caps["resources"]:
        if approval.action == "read":
            raise Problem(409, "mcp_resources_unavailable")
        return {"capabilities": caps, "resources": [], "has_more": False, "trusted": False}
    if approval.action == "discover":
        return listed(session.exchange("resources/list"), approval.server.resources) | {
            "capabilities": caps, "trusted": False}
    return content(session.exchange("resources/read", {"uri": approval.uri}), approval.uri)


@contextmanager
def cancel_on_disconnect(connection, control):
    """Interrupt the tracked outbound socket when the local HTTP client leaves."""
    if not hasattr(select, "POLLRDHUP"):
        # The total deadline still applies on platforms without Linux poll flags.
        yield
        return
    poll = select.poll()
    poll.register(connection, select.POLLRDHUP | select.POLLHUP | select.POLLERR)
    done = threading.Event()

    def watch():
        while not done.wait(.05):
            if poll.poll(0):
                control.stop("client_disconnected")
                return

    thread = threading.Thread(target=watch, daemon=True, name="sora-mcp-disconnect")
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def run(engine, workspace, action, body, authorize, request_id, connection):
    reason = "mcp_internal_error"
    try:
        fields = DiscoverApproval.__required_keys__ if action == "discover" else ReadApproval.__required_keys__
        if (body.keys() != fields or body["approve"] is not True
                or any(type(body[key]) is not str for key in fields - {"approve"})):
            raise Problem(400, "mcp_approval_required")
        if not engine.mcp_servers:
            raise Problem(404, "mcp_disabled")
        server = next((server for server in engine.mcp_servers
                       if (server.workspace, server.name) == (workspace, body["server"])), None)
        if server is None:
            raise Problem(404, "mcp_server_not_found")
        approval = Approval(server, workspace, action, body["snapshot"], body.get("uri"))
        if not POLICY.authorize(action, "owner", server.snapshot, approval).allowed:
            raise Problem(403, "mcp_approval_mismatch")
        with engine.read_only_control(TIMEOUT, authorize) as control:
            try:
                with cancel_on_disconnect(connection, control):
                    result = request(approval, control)
                control.check()
                reason = "completed"
                return result
            except (ProtocolError, ProviderFailure, OSError, client.HTTPException, UnicodeError) as error:
                if control.reason == "client_disconnected":
                    raise Problem(409, "mcp_cancelled") from None
                if (control.reason == "provider_timeout" or control.remaining() <= 0
                        or isinstance(error, TimeoutError)):
                    raise Problem(504, "mcp_timeout") from None
                if control.reason == "server_shutdown":
                    raise Problem(503, "draining") from None
                raise Problem(502, "mcp_response_rejected") from None
    except Problem as error:
        reason = error.code
        raise
    finally:
        event("mcp_operation", "mcp", request_id=request_id, stage=action, reason=reason)
