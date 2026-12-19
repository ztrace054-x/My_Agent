"""Bounded provider streaming with explicit native tool and endpoint admission."""
import base64
from hashlib import sha256
import http.client
import json
import math
import os
import re
from pathlib import Path
from queue import Empty, Queue
import socket
from select import select
import threading
from dataclasses import dataclass, field
from typing import Protocol, Iterator
from urllib.parse import urlsplit

from app.core.config import reject_constant, unique_object
from .calculator import MAX_EXPRESSION
from .nexus_tools import ToolCall, ToolRejected, ToolRun, calculator_scope
from .instructions import wire_messages
from .openai_capabilities import CHAT, RESPONSES, MODELS, QUOTA_CODES, RATE_CODES
from .usage import Attempt, monotonic, utc
from .routing import CAPABILITIES, VISION_CAPABILITY, Profile, load_profiles, prompt_size

class ProviderFailure(Exception):
    pass

def configuration_failure(provider):
    if getattr(provider, "model_retired", False):
        return "provider_model_retired"
    if getattr(provider, "model_endpoint_unsupported", False):
        return "provider_unsupported_capability"
    if getattr(provider, "offline", False):
        return "offline_mode"
    if getattr(provider, "configuration_error", False):
        return "invalid_provider_configuration"
    return None if provider.configured else "provider_not_configured"


class AIProvider(Protocol):
    name: str
    model: str
    timeout: float
    configured: bool
    demo: bool
    def stream(self, messages: list[dict], control: "Control") -> Iterator[str]: ...

# libc hostname lookup cannot be interrupted safely from Python. Bound the
# number of outstanding lookups independently of inference workers.
DNS_SLOTS = threading.BoundedSemaphore(4)
CONNECT_SECONDS = 5
HEADER_SECONDS = 15
FIRST_BYTE_SECONDS = 10
IDLE_SECONDS = 10


def resolve(host, port, control, deadline):
    if not DNS_SLOTS.acquire(blocking=False):
        raise ProviderFailure("provider_dns_capacity")
    result = Queue(maxsize=1)

    def lookup():
        try:
            result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError as exc:
            result.put(exc)
        finally:
            DNS_SLOTS.release()

    try:
        threading.Thread(target=lookup, daemon=True, name="sora-dns").start()
    except RuntimeError:
        DNS_SLOTS.release()
        raise
    while True:
        control.check()
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            addresses = result.get(timeout=min(.05, remaining))
        except Empty:
            continue
        if isinstance(addresses, OSError):
            raise addresses
        return addresses


class Control:
    def __init__(self, timeout=None):
        self.deadline = monotonic() + timeout if timeout is not None else None
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.socket = None
        self.completed = False
        self.attempts = []
        self.category = "conversation"
        self.memory = ""
        self.knowledge = ""
        self.skill_references = None
        self.prompt = None
        self.max_output_tokens = None
        self.on_attempt = None
        self.preflight_payload = None
        self.reason = None
        self.budgeted = False

    def remaining(self):
        return max(0, self.deadline - monotonic())

    def stop(self, reason):
        with self.lock:
            if self.reason or self.completed:
                return False
            self.reason = reason
            self.event.set()
            if self.socket is not None:
                try:
                    self.socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            return True

    def track(self, sock):
        with self.lock:
            self.check()
            self.socket = sock

    def complete(self):
        with self.lock:
            if not self.reason and self.remaining() <= 0:
                self.reason = "provider_timeout"
            self.completed = True
            return self.reason

    def check(self):
        if self.event.is_set():
            raise ProviderFailure(self.reason)
        if self.deadline is not None and self.remaining() <= 0:
            raise ProviderFailure("provider_timeout")

    def connect(self, address, timeout, source_address=None, *, address_allowed=None):
        deadline = monotonic() + min(timeout, self.remaining())
        addresses = resolve(*address, self, deadline)
        # Validate the resolved endpoints before opening any socket. Connect
        # directly to those endpoints so DNS cannot change between check and use.
        if address_allowed is not None and (
                not addresses or any(not address_allowed(row[4]) for row in addresses)):
            raise OSError("Disallowed network address")
        error = OSError("No provider address")
        for family, kind, protocol, _, endpoint in addresses:
            self.check()
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            sock = socket.socket(family, kind, protocol)
            try:
                self.track(sock)
                if source_address:
                    sock.bind(source_address)
                # Give cancellation a bounded wait even before connect succeeds.
                sock.setblocking(False)
                try:
                    sock.connect(endpoint)
                except BlockingIOError:
                    while True:
                        self.check()
                        remaining = deadline - monotonic()
                        if remaining <= 0:
                            raise TimeoutError
                        _, writable, exceptional = select([], [sock], [sock], min(.05, remaining))
                        if writable or exceptional:
                            break
                    if code := sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                        raise OSError(code, "Provider connect failed")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                sock.settimeout(remaining)  # Also bounds the TLS handshake.
                return sock
            except OSError as exc:
                error = exc
                sock.close()
            except BaseException:
                sock.close()
                raise
        raise error


def connect_tls(conn, control):
    """Track both raw and TLS sockets so cancellation interrupts the handshake."""
    http.client.HTTPConnection.connect(conn)
    conn.sock = conn._context.wrap_socket(conn.sock, server_hostname=conn.host,
                                         do_handshake_on_connect=False)
    control.track(conn.sock)
    conn.sock.do_handshake()


class PhaseDeadline:
    """Interrupt even a response that keeps its socket active with partial lines."""
    def __init__(self, control):
        self.control = control
        self.condition = threading.Condition()
        self.current = None
        self.closed = False
        self.worker = threading.Thread(target=self.watch, daemon=True, name="sora-provider-deadline")
        self.worker.start()

    def set(self, stage=None, seconds=None):
        with self.condition:
            self.current = (stage, monotonic() + min(seconds, self.control.remaining())) if stage else None
            self.condition.notify()

    def watch(self):
        with self.condition:
            while not self.closed:
                if self.current is None:
                    self.condition.wait()
                    continue
                stage, deadline = self.current
                remaining = deadline - monotonic()
                if remaining > 0:
                    self.condition.wait(remaining)
                else:
                    if self.control.stop("provider_timeout"):
                        self.control.failure_stage = stage
                    self.current = None

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify()
        self.worker.join()

@dataclass(frozen=True)
class Config:
    name: str
    model: str
    base: str
    key: str = field(repr=False)
    timeout: float = 30
    @classmethod
    def load(cls):
        get=os.environ.get
        try:
            timeout=float(get("MY_AGENT_TIMEOUT","30"))
            if not math.isfinite(timeout) or not 1 <= timeout <= 180:
                raise ValueError
            name=get("MY_AGENT_PROVIDER","OpenAI-compatible")
            model=get("MY_AGENT_MODEL","")
            base=get("MY_AGENT_BASE_URL","").rstrip("/")
            key=get("MY_AGENT_API_KEY","")
            if not name.strip() or not re.fullmatch(r"[\w .-]{1,60}",name) or not re.fullmatch(r"[\w./:-]{0,160}",model):
                raise ValueError
            if base:
                u=urlsplit(base)
                if not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment or not (
                    u.scheme=="https" or (u.scheme=="http" and u.hostname in ("127.0.0.1","::1","localhost"))):
                    raise ValueError
                _=u.port
            if any(ord(c)<33 or ord(c)>126 for c in key):
                raise ValueError
            return cls(name,model,base,key,timeout)
        except ValueError:
            raise ValueError("invalid_provider_configuration") from None

def stream_object(data):
    try:
        packet = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                            parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise ProviderFailure("invalid_stream") from None
    if not isinstance(packet, dict):
        raise ProviderFailure("invalid_stream")
    return packet


def completion_packet(data):
    packet = stream_object(data)
    if "error" in packet:
        raise ProviderFailure("provider_error")
    if not isinstance(packet.get("choices"), list):
        raise ProviderFailure("invalid_stream")
    return packet


class ChatCompletions:
    demo=False
    endpoint = "/chat/completions"
    paid_caps = None

    def request_headers(self):
        return {"Authorization": "Bearer " + self.config.key, "Content-Type": "application/json",
                "Accept": "text/event-stream"}

    def stream_decoder(self, control):
        return None

    def prepare_payload(self, assembled, control):
        return self.request_payload(assembled, control.max_output_tokens)

    def __init__(self, config):
        self.config=config
        self.name,self.model,self.timeout=config.name,config.model,config.timeout
        self.configured=bool(config.base and config.key and config.model)

    def request_payload(self, messages, output_tokens):
        payload = dict(model=self.model, messages=messages, stream=True)
        if output_tokens is not None:
            payload["max_tokens"] = output_tokens
        if self.name == "Gemini":
            payload["stream_options"] = {"include_usage": True}
        return payload

    def stream(self,messages,control):
        u=urlsplit(self.config.base)
        transport=http.client.HTTPSConnection if u.scheme=="https" else http.client.HTTPConnection
        conn = None
        owns_deadline = control.deadline is None
        if owns_deadline:
            control.deadline = monotonic() + self.timeout
        response = None
        phase = "connect"
        watchdog = None
        attempt = None
        decoder = None
        consumer_seconds = 0.0
        try:
            control.check()
            if monotonic() < getattr(self, "_auth_retry_after", 0):
                raise ProviderFailure("provider_auth")
            if monotonic() < getattr(self, "_quota_retry_after", 0):
                raise ProviderFailure("research_quota" if control.category == "deep research" else "provider_quota")
            assembled = control.prompt.messages if control.prompt is not None else wire_messages(
                messages, control.memory, control.knowledge, references=control.skill_references
            )
            payload = self.prepare_payload(assembled, control)
            body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            # Evaluation-only preflight receives the exact serialized body.
            # Denial precedes DNS, opening a socket, and attempt telemetry.
            if preflight := getattr(control, "preflight_payload", None):
                preflight(self.config.base, body)
                control.check()
            check_tool_session(control)
            if self.paid_caps is not None:
                bound = None
                if self.name == "OpenAI":
                    from .usage import spend_reservation
                    bound = spend_reservation(self.model, payload.get("max_output_tokens",
                                              payload.get("max_completion_tokens")))
                    limit = os.getenv("SORA_OPENAI_TURN_NANO_USD")
                    if limit is not None:
                        if (not re.fullmatch(r"[1-9][0-9]{0,17}", limit) or bound is None
                                or any(a.reservation is None for a in control.attempts)
                                or sum(a.reservation for a in control.attempts) + bound > int(limit)):
                            raise ProviderFailure("provider_budget_exceeded")
                reserve = getattr(control, "reserve_paid", None)
                if reserve is None:
                    raise ProviderFailure("paid_budget_unavailable")
                if not reserve(self.name, self.paid_caps):
                    raise ProviderFailure("paid_request_budget")
                control.check()
            conn = transport(u.hostname, u.port, timeout=self.timeout)
            conn._create_connection = control.connect
            attempt = Attempt(context_messages=len(assembled),
                              context_chars=sum(len(value) if isinstance(value, str) else len(
                                  json.dumps(value, separators=(",", ":"), ensure_ascii=False))
                                  for value in (row["content"] for row in assembled)))
            if self.paid_caps is not None:
                attempt.reservation = bound
            attempt.category = control.category
            attempt.endpoint, attempt.request_bytes = self.endpoint, len(body)
            control.attempts.append(attempt)
            if control.on_attempt is not None:
                control.on_attempt(attempt, len(control.attempts) - 1)
            attempt.clock = monotonic()
            watchdog = PhaseDeadline(control)
            conn.timeout = min(CONNECT_SECONDS, control.remaining())
            watchdog.set(phase, CONNECT_SECONDS)
            try:
                if isinstance(conn, http.client.HTTPConnection) and u.scheme == "https":
                    connect_tls(conn, control)
                else:
                    conn.connect()
                    control.track(conn.sock)
            except TimeoutError:
                raise
            except OSError:
                control.check()
                raise ProviderFailure("provider_network") from None
            control.check()

            if conn.sock is not None:
                conn.sock.settimeout(min(HEADER_SECONDS, control.remaining()))
            phase = "headers"
            watchdog.set(phase, HEADER_SECONDS)
            check_tool_session(control)
            control.check()
            conn.request("POST",u.path.rstrip("/") + self.endpoint, body, self.request_headers())
            response = conn.getresponse()
            watchdog.set()
            control.check()
            if hasattr(self,"observe_headers"):
                self.observe_headers(response)
            if response.status in (401, 403):
                self._auth_retry_after = monotonic() + 30
            if response.status == 429:
                self._quota_retry_after = monotonic() + 30
                reason = "research_quota" if control.category == "deep research" else "provider_quota"
                if inspect := getattr(self, "quota_error", None):
                    phase = "error_headers"
                    if control.socket is not None:
                        control.socket.settimeout(min(1, control.remaining()))
                    watchdog.set(phase, min(1, control.remaining()))
                    reason = inspect(response) or reason
                    watchdog.set()
                    control.check()
                raise ProviderFailure(reason)
            if self.paid_caps is not None:
                if response.status in (500, 502, 503, 504, 529):
                    raise ProviderFailure("provider_unavailable")
                if response.status in (400, 404, 413, 422):
                    raise ProviderFailure("provider_request_rejected")
            if response.status!=200:
                raise ProviderFailure("provider_auth" if response.status in (401,403) else "provider_http_error")
            if response.headers.get_content_type()!="text/event-stream":
                raise ProviderFailure("invalid_stream")
            finished=False
            decoder = self.stream_decoder(control)
            total=0
            fields = bytearray()
            phase = "first_byte"
            while True:
                control.check()
                if getattr(decoder, "completed", False):
                    # Responses terminates with an event, not a [DONE] frame.
                    data = b"[DONE]"
                    packet = data
                else:
                    cap = FIRST_BYTE_SECONDS if phase == "first_byte" else IDLE_SECONDS
                    if control.socket is not None:
                        control.socket.settimeout(min(cap, control.remaining()))
                    watchdog.set(phase, cap)
                    try:
                        raw = response.readline(65537)
                    except TimeoutError:
                        raise
                    except (OSError, http.client.HTTPException):
                        control.check()
                        raise ProviderFailure("incomplete_stream") from None
                    watchdog.set()
                    control.check()
                    phase = "stream_idle"
                    total+=len(raw)
                    if not raw or len(raw)>65536 or total>4000000:
                        raise ProviderFailure("incomplete_stream")
                    # SSE dispatches on the blank line, including for [DONE].
                    # A dropped connection must not complete an unfinished event.
                    if raw not in (b"\n", b"\r\n"):
                        if raw.startswith(b"data:"):
                            fields.extend(raw[5:].removeprefix(b" ").rstrip(b"\r\n") + b"\n")
                            if len(fields) > 65536:
                                raise ProviderFailure("invalid_stream")
                        continue
                    data = bytes(fields).strip()
                    fields.clear()
                    if not data:
                        continue
                    packet = decoder(data) if decoder is not None else None
                if decoder is not None and packet is None:
                    continue
                if data == b"[DONE]" or packet == b"[DONE]":
                    if not finished:
                        raise ProviderFailure("incomplete_stream")
                    if verified := getattr(decoder, "verified_output", None):
                        control.check()
                        attempt.first_ms = (monotonic() - attempt.clock) * 1000
                        output = verified()
                        paused = monotonic()
                        try:
                            yield output
                        finally:
                            consumer_seconds += monotonic() - paused
                        control.check()
                    if attempt.first_ms is None:
                        raise ProviderFailure("empty_response")
                    attempt.success = True
                    return
                packet = completion_packet(data) if decoder is None else packet
                attempt.observe(packet)
                if hasattr(self,"observe_usage"):
                    self.observe_usage(packet)
                for choice in packet["choices"]:
                    if not isinstance(choice, dict) or type(choice.get("index", 0)) is not int:
                        raise ProviderFailure("invalid_stream")
                    if choice.get("index",0)!=0:
                        continue
                    delta = choice.get("delta")
                    if finished or not isinstance(delta, dict):
                        raise ProviderFailure("invalid_stream")
                    reason = choice.get("finish_reason")
                    if reason in ("content_filter", "refusal") and self.paid_caps is not None:
                        raise ProviderFailure("provider_declined")
                    if reason not in (None, "stop", "length"):
                        raise ProviderFailure("incomplete_response")
                    if self.paid_caps is not None and delta.get("refusal"):
                        raise ProviderFailure("provider_declined")
                    text = delta.get("content")
                    if text is not None and not isinstance(text, str):
                        raise ProviderFailure("invalid_stream")
                    if text:
                        try:
                            text.encode("utf-8")
                        except UnicodeError:
                            raise ProviderFailure("invalid_stream") from None
                        if attempt.first_ms is None:
                            attempt.first_ms = (monotonic() - attempt.clock) * 1000
                        paused = monotonic()
                        try:
                            yield text
                        finally:
                            consumer_seconds += monotonic() - paused
                    # The output limit can arrive with a final usable delta.
                    if reason == "length":
                        raise ProviderFailure("incomplete_response")
                    finished = reason == "stop"
        except TimeoutError:
            control.failure_stage = phase
            raise ProviderFailure("provider_timeout") from None
        finally:
            if watchdog is not None:
                watchdog.close()
                if control.reason == "provider_timeout" and not hasattr(control, "failure_stage"):
                    control.failure_stage = phase
            try:
                if response is not None:
                    response.close()
            finally:
                if conn is not None:
                    conn.close()
                if owns_deadline:
                    control.deadline = None
            if getattr(decoder, "partial", None):
                control.partial_response = decoder.partial
            if attempt is not None:
                if terminal_usage := getattr(decoder, "terminal_usage", None):
                    attempt.observe({"usage": terminal_usage})
                attempt.provider_ms = (monotonic() - attempt.clock - consumer_seconds) * 1000
                attempt.finished = utc()

class GroqFree(ChatCompletions):
    """Fixed evaluation destination; the owner confirms free plan in Groq Console."""
    def __init__(self,timeout):
        super().__init__(Config("GroqCloud","openai/gpt-oss-120b","https://api.groq.com/openai/v1",
                                os.getenv("GROQ_API_KEY",""),timeout))
        self.confirmed=os.getenv("MY_AGENT_GROQ_FREE_CONFIRMED")=="yes"
        self.marker=Path(os.getenv("XDG_STATE_HOME") or Path.home()/".local/state")/"my-agent/groq-quota-stop"
        self.lock=threading.Lock()
        self.metrics={}
        self.quota_snapshot = None

    def stream(self,messages,control):
        if not self.confirmed:
            raise ProviderFailure("confirm_free_plan")
        while not self.lock.acquire(timeout=.05):
            control.check()
        try:
            control.check()
            if self.marker.exists():
                raise ProviderFailure("groq_quota_stop")
            if control.budgeted and control.prompt is not None and not self.quota_fits(
                    prompt_size(control.prompt), control.max_output_tokens, 1):
                raise ProviderFailure("provider_quota_budget")
            yield from super().stream(messages, control)
        finally:
            self.lock.release()

    def quota_fits(self, context_bytes, output_tokens, calls):
        snapshot = self.quota_snapshot
        if snapshot is None or monotonic() - snapshot[0] > 30:
            return True  # Missing or stale estimates are not live quota.
        _, requests, tokens = snapshot
        return ((requests is None or requests >= calls)
                and (tokens is None or tokens >= context_bytes + output_tokens))

    def observe_headers(self,response):
        for name in ("x-ratelimit-remaining-requests","x-ratelimit-remaining-tokens","retry-after"):
            value=response.getheader(name)
            self.metrics[name]=int(value) if value and value.isascii() and value.isdigit() and len(value)<12 else None
        self.quota_snapshot = (monotonic(), self.metrics["x-ratelimit-remaining-requests"],
                               self.metrics["x-ratelimit-remaining-tokens"])
        if response.status==429 or 0 in (self.metrics["x-ratelimit-remaining-requests"],self.metrics["x-ratelimit-remaining-tokens"]):
            self.marker.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            self.marker.touch(mode=0o600)
            if response.status==429:
                raise ProviderFailure("groq_quota_stop")

    def observe_usage(self,packet):
        usage=packet.get("usage") or (packet.get("x_groq") or {}).get("usage")
        if isinstance(usage,dict):
            for name in ("prompt_tokens","completion_tokens","total_tokens"):
                if type(usage.get(name)) is int:
                    self.metrics[name]=usage[name]

class Gemini(ChatCompletions):
    """Google's fixed OpenAI-compatible endpoint; credentials stay server-side."""
    def __init__(self, timeout):
        model = os.getenv("MY_AGENT_MODEL") or "gemini-2.5-flash"
        key = os.getenv("GEMINI_API_KEY", "")
        if not re.fullmatch(r"gemini-[\w.-]{1,140}", model) or any(
            ord(c) < 33 or ord(c) > 126 for c in key
        ):
            raise ValueError("invalid_provider_configuration")
        super().__init__(Config("Gemini", model,
            "https://generativelanguage.googleapis.com/v1beta/openai", key, timeout))


def fixed_provider_config(name, base, timeout, *, legacy_free=False):
    prefix = "SORA_" + name.upper() + "_"
    paid, free = os.getenv(prefix + "PAID_CONFIRMED"), os.getenv(prefix + "FREE_CONFIRMED")
    if paid not in (None, "", "no", "yes") or (legacy_free and paid == free == "yes"):
        raise ValueError("invalid_provider_configuration")
    if paid != "yes" and not (legacy_free and free == "yes"):
        return Config(name, "", base, "", timeout), None
    model, key = os.getenv(prefix + "MODEL", ""), os.getenv(name.upper() + "_API_KEY", "")
    if (model and (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,159}", model)
                   or model.lower().startswith("sk-") or model == key)
            or len(key) > 1024 or any(not 33 <= ord(c) <= 126 for c in key)):
        raise ValueError("invalid_provider_configuration")
    caps = None
    if paid == "yes":
        raw = (os.getenv(prefix + "REQUESTS_PER_DAY", ""), os.getenv(prefix + "REQUESTS_PER_MONTH", ""))
        if any(not re.fullmatch(r"[1-9][0-9]{0,4}", value) for value in raw):
            raise ValueError("invalid_provider_configuration")
        caps = tuple(map(int, raw))
        if not 1 <= caps[0] <= caps[1] <= 10000:
            raise ValueError("invalid_provider_configuration")
    return Config(name, model, base, key, timeout), caps


def check_tool_session(control):
    valid = getattr(control, "continuation_valid", None)
    if valid is not None and not valid():
        raise ProviderFailure("tool_approval_revoked")
    matches = getattr(control, "tool_binding_valid", None)
    if matches is not None and not matches():
        raise ProviderFailure("tool_approval_revoked")
    allowed = getattr(control, "tool_session_allowed", None)
    if allowed is not None and not allowed():
        raise ProviderFailure("tool_approval_revoked")


def native_scope(control):
    scope = getattr(control, "tool_scope", None)
    if scope is None and (expression := getattr(control, "native_calculation", None)) is not None:
        try:
            return calculator_scope(expression)
        except ToolRejected:
            raise ProviderFailure("invalid_tool_call") from None
    return scope


def tool_output(scope, ident, arguments, control):
    """Render only the local receipt; output authorization is not transferable."""
    def active():
        control.check()
        check_tool_session(control)
        return True

    try:
        call = ToolCall(scope.definition.name, ident, arguments)
        if getattr(control, "tool_receipt", None) is not None:
            raise ToolRejected("tool_budget_exhausted")
        runner = ToolRun(scope, authorized=active, cancelled=lambda: False)
        receipt = runner.execute(call.name, call.call_id, call.arguments_json, terminal=True)
        control.tool_receipt = receipt
    except ToolRejected:
        raise ProviderFailure("invalid_tool_call") from None
    control.local_tool_count = getattr(control, "local_tool_count", 0) + 1
    control.tool_value = receipt.result()["value"]
    control.attempts[-1].tool_count = 1
    if receipt.name == "mean":
        return f"OpenAI tool request verified. Local mean: {control.tool_value}."
    return f"OpenAI tool request verified. Local calculation: {control.tool_value}."


def bind_continuation(control, items):
    """Freeze the decoder's correlated call, reasoning and verified local result."""
    receipt = control.tool_receipt
    encoded = json.dumps(items, ensure_ascii=False, allow_nan=False)
    control.tool_continuation = items

    def unchanged():
        try:
            return (control.tool_receipt == receipt and control.tool_value == receipt.result()["value"]
                    and json.dumps(control.tool_continuation, ensure_ascii=False, allow_nan=False) == encoded)
        except (AttributeError, TypeError, ValueError, RecursionError):
            return False

    control.continuation_valid = unchanged
    control.continuation_payload = lambda: json.loads(encoded)


class OpenAIToolStream:
    """Exactly one permitted function; never print model/tool arguments or prose."""

    def __init__(self, scope, control):
        self.scope = scope
        self.control = control
        self.arguments = ""
        self.ident = None
        self.verified = False

    def __call__(self, data):
        if data == b"[DONE]":
            return b"[DONE]"
        packet = completion_packet(data)
        choices = packet["choices"]
        if not choices:
            return packet  # The standard usage trailer remains request-local.
        if self.verified or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderFailure("invalid_tool_call")
        choice = choices[0]
        if type(choice.get("index")) is not int or choice["index"] != 0:
            raise ProviderFailure("invalid_tool_call")
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            raise ProviderFailure("invalid_tool_call")
        reason = choice.get("finish_reason")
        if delta.get("refusal") or reason == "content_filter":
            raise ProviderFailure("provider_declined")
        if delta.get("content") not in (None, "") or "function_call" in delta:
            raise ProviderFailure("invalid_tool_call")
        if "tool_calls" in delta:
            calls = delta["tool_calls"]
            if (not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict)
                    or type(calls[0].get("index")) is not int or calls[0]["index"] != 0):
                raise ProviderFailure("invalid_tool_call")
            call = calls[0]
            function = call.get("function")
            if not isinstance(function, dict) or set(function) - {"name", "arguments"}:
                raise ProviderFailure("invalid_tool_call")
            if self.ident is None:
                ident = call.get("id")
                if (not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", ident)
                        or call.get("type") != "function" or function.get("name") != self.scope.definition.name):
                    raise ProviderFailure("invalid_tool_call")
                self.ident = ident
            elif any(key in call for key in ("id", "type")) or "name" in function:
                raise ProviderFailure("invalid_tool_call")
            part = function.get("arguments", "")
            if not isinstance(part, str) or len(self.arguments) + len(part) > 4 * MAX_EXPRESSION:
                raise ProviderFailure("invalid_tool_call")
            self.arguments += part
        if reason is None:
            return {"choices": [], "usage": packet.get("usage")}
        if reason == "length":
            raise ProviderFailure("incomplete_response")
        if reason != "tool_calls" or not self.ident:
            raise ProviderFailure("invalid_tool_call")
        try:
            args = json.loads(self.arguments, object_pairs_hook=unique_object, parse_constant=reject_constant)
        except (ValueError, RecursionError):
            raise ProviderFailure("invalid_tool_call") from None
        if type(args) is not dict or args != dict(self.scope._arguments):
            raise ProviderFailure("invalid_tool_call")
        self.verified = True
        return {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": packet.get("usage")}

    def verified_output(self):
        if not self.verified:
            raise ProviderFailure("incomplete_stream")
        result = tool_output(self.scope, self.ident, self.arguments, self.control)
        if getattr(self.control, "native_roundtrip", False):
            call = {"type": "function", "id": self.ident, "function": {
                "name": self.scope.definition.name, "arguments": self.arguments}}
            bind_continuation(self.control, [
                {"role": "assistant", "tool_calls": [call]},
                {"role": "tool", "tool_call_id": self.ident, "content": self.control.tool_value}])
        return result


class OpenAI(ChatCompletions):
    """Opt-in, explicitly selected protocol at the fixed OpenAI API origin."""

    # Conservative SORA limits, not claims about model capabilities or quota.
    default_profile = Profile(frozenset(CAPABILITIES), 65536, 2048, 131072, 2, 100)

    def __init__(self, timeout):
        cfg, self.paid_caps = fixed_provider_config("OpenAI", "https://api.openai.com/v1", timeout,
                                                    legacy_free=True)
        self.chat_schema = os.getenv("SORA_OPENAI_CHAT_SCHEMA", "developer")
        if cfg.model and self.chat_schema not in {"developer", "legacy-system"}:
            raise ValueError("invalid_provider_configuration")
        self.api_mode = os.getenv("SORA_OPENAI_ENDPOINT", CHAT)
        self.wire_profile = MODELS.get(cfg.model)
        self.model_retired = bool(self.wire_profile and self.wire_profile.retired)
        self.model_endpoint_unsupported = bool(self.wire_profile and self.wire_profile.chat
                                               and self.api_mode == CHAT and self.chat_schema == "legacy-system")
        if cfg.model and self.api_mode not in {CHAT, RESPONSES}:
            raise ValueError("invalid_provider_configuration")
        if cfg.model and not self.model_retired and self.api_mode == RESPONSES and (
                self.paid_caps is None or self.chat_schema != "developer"
                or not self.wire_profile or not self.wire_profile.responses):
            raise ValueError("invalid_provider_configuration")
        self.endpoint = "/" + self.api_mode
        native = self.wire_profile and (
            self.wire_profile.responses_tools if self.api_mode == RESPONSES else self.wire_profile.chat_tools)
        self.native_calculator = bool(native and self.paid_caps is not None and self.chat_schema == "developer"
                                      and os.getenv("SORA_OPENAI_CALCULATOR_TOOL") == "yes")
        self.native_mean = bool(native and self.paid_caps is not None and self.chat_schema == "developer"
                                and os.getenv("SORA_OPENAI_MEAN_TOOL") == "yes")
        follow_up = self.api_mode == RESPONSES or os.getenv("SORA_OPENAI_CHAT_ROUNDTRIP") == "yes"
        self.native_roundtrip = (self.native_calculator and follow_up
                                 and os.getenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP") == "yes")
        self.mean_roundtrip = (self.native_mean and follow_up
                               and os.getenv("SORA_OPENAI_MEAN_ROUNDTRIP") == "yes")
        super().__init__(cfg)

    def prompt_size(self, prompt):
        # The serialized role changes by exactly three ASCII bytes per system row.
        if getattr(self, "chat_schema", "developer") == "legacy-system":
            return prompt_size(prompt)
        return prompt_size(prompt) + sum(len("developer") - len("system")
                                         for row in prompt.messages if row["role"] == "system")

    @staticmethod
    def image_messages(image, policy):
        encoded = base64.b64encode(image).decode("ascii")
        return ({"role": "system", "content": policy},
                {"role": "user", "content": [
                    {"type": "text", "text": "Describe this image."},
                    {"type": "image_url", "image_url": {
                        "url": "data:image/png;base64," + encoded, "detail": "low"}},
                ]})

    def request_payload(self, messages, output_tokens):
        legacy = getattr(self, "chat_schema", "developer") == "legacy-system"
        if not legacy:
            messages = [dict(row, role="developer") if row["role"] == "system" else row for row in messages]
        cap = self.default_profile.output_tokens if output_tokens is None else output_tokens
        if getattr(self, "api_mode", CHAT) == RESPONSES:
            if any(type(row.get("content")) is not str for row in messages):
                raise ProviderFailure("provider_unsupported_capability")
            return {"model": self.model, "input": messages, "stream": True, "store": False,
                    "max_output_tokens": cap}
        return {"model": self.model, "messages": messages, "stream": True, "store": False,
                "max_tokens" if legacy else "max_completion_tokens": cap,
                "stream_options": {"include_usage": True}}

    def prepare_payload(self, assembled, control):
        payload = super().prepare_payload(assembled, control)
        if getattr(control, "tool_continuation", None):
            if not getattr(control, "continuation_valid", lambda: False)():
                raise ProviderFailure("tool_approval_revoked")
            # Detach before serialization so a later mutation cannot alter the body.
            continuation = control.continuation_payload()
            receipt = getattr(control, "tool_receipt", None)
            permitted = {"calculate": self.native_roundtrip, "mean": self.mean_roundtrip}
            if (not receipt or not permitted.get(receipt.name) or not getattr(control, "native_roundtrip", False)
                    or len(control.attempts) != 1 or not control.attempts[0].success):
                raise ProviderFailure("provider_unsupported_capability")
            key = "input" if self.api_mode == RESPONSES else "messages"
            payload[key] = [*payload[key], *continuation]
            if self.api_mode == CHAT:
                payload["reasoning_effort"] = self.wire_profile.chat_tools
            return payload
        scope = native_scope(control)
        if scope is not None:
            if control.attempts:
                raise ProviderFailure("provider_budget_exceeded")
            enabled = {"calculate": self.native_calculator, "mean": self.native_mean}
            if not enabled.get(scope.definition.name):
                raise ProviderFailure("provider_unsupported_capability")
            try:
                function = scope.wire_function()
            except ToolRejected:
                raise ProviderFailure("invalid_tool_call") from None
            if self.api_mode == RESPONSES:
                if getattr(control, "native_roundtrip", False):
                    payload["include"] = ["reasoning.encrypted_content"]
                tool = {"type": "function", **function}
                choice = {"type": "function", "name": function["name"]}
            else:
                tool = {"type": "function", "function": function}
                choice = {"type": "function", "function": {"name": function["name"]}}
                payload["reasoning_effort"] = self.wire_profile.chat_tools
            payload.update(tools=[tool], tool_choice=choice, parallel_tool_calls=False)
        return payload

    @staticmethod
    def quota_error(response):
        if response.headers.get_content_type() != "application/json":
            return None
        try:
            raw = response.read(4097)
            if len(raw) > 4096:
                return None
            payload = json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            return None
        error = payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict):
            return None
        code, kind = error.get("code"), error.get("type")
        if (isinstance(code, str) and code in QUOTA_CODES) or kind == "insufficient_quota":
            return "provider_quota_exhausted"
        if (isinstance(code, str) and code in RATE_CODES) or kind == "rate_limit_error":
            return "provider_rate_limit"
        return None

    def stream_decoder(self, control):
        scope = native_scope(control)
        if getattr(self, "api_mode", CHAT) == RESPONSES:
            from .nexus_responses import ResponsesStream
            if getattr(control, "tool_continuation", None):
                return ResponsesStream(ProviderFailure)
            decoder = ResponsesStream(ProviderFailure, scope=scope)
            if scope is not None:
                def execute(call_id, args):
                    result = tool_output(scope, call_id, args, control)
                    if getattr(control, "native_roundtrip", False):
                        bind_continuation(control, decoder.continuation_items(control.tool_value))
                    return result

                decoder.execute_calculator = execute
            return decoder
        if getattr(control, "tool_continuation", None):
            return None
        return OpenAIToolStream(scope, control) if scope is not None else None

    def stream(self, messages, control):
        if reason := configuration_failure(self):
            raise ProviderFailure(reason)
        if native_scope(control) is not None or getattr(control, "tool_continuation", None):
            def binding():
                original = control.prompt.messages if control.prompt is not None else messages
                context = sha256(json.dumps(original, ensure_ascii=False, sort_keys=True).encode()).digest()
                return (context, self.name, self.model, self.api_mode, self.endpoint, self.config.base,
                        self.paid_caps, os.getenv("SORA_OPENAI_TURN_NANO_USD"), native_scope(control),
                        control.max_output_tokens, getattr(control, "native_roundtrip", False),
                        getattr(control, "tool_session_allowed", None))

            if not control.attempts:
                control.tool_binding = binding()
            control.tool_binding_valid = lambda: binding() == getattr(control, "tool_binding", None)
            check_tool_session(control)
        yield from super().stream(messages, control)


class AnthropicEvents:
    """Convert the documented native text-event subset to internal stream packets."""

    def __init__(self):
        self.started = False
        self.final = False
        self.block = None
        self.next_index = 0
        self.usage = {}
        self.normalized = {}

    def tokens(self, value, *, final=False):
        if not isinstance(value, dict):
            return
        for name in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            if name == "output_tokens" and not final:
                continue
            token = value.get(name)
            if type(token) is int and 0 <= token < 2**61:
                self.usage[name] = token
        values = self.usage
        if "input_tokens" in values:
            self.normalized["prompt_tokens"] = sum(values.get(name, 0) for name in
                                                   ("input_tokens", "cache_read_input_tokens",
                                                    "cache_creation_input_tokens"))
        for source, target in (("output_tokens", "completion_tokens"),
                               ("cache_read_input_tokens", "cached_input_tokens"),
                               ("cache_creation_input_tokens", "cache_creation_input_tokens")):
            if source in values:
                self.normalized[target] = values[source]
        if "prompt_tokens" in self.normalized and "completion_tokens" in self.normalized:
            self.normalized["total_tokens"] = self.normalized["prompt_tokens"] + self.normalized["completion_tokens"]

    def __call__(self, data):
        packet = stream_object(data)
        kind = packet.get("type")
        if not isinstance(kind, str):
            raise ProviderFailure("invalid_stream")
        if kind == "error":
            detail = packet.get("error")
            code = detail.get("type") if isinstance(detail, dict) else None
            raise ProviderFailure("provider_unavailable" if code == "overloaded_error" else "provider_error")
        if kind == "ping":
            return None
        if kind == "message_start":
            msg = packet.get("message")
            if self.started or not isinstance(msg, dict):
                raise ProviderFailure("invalid_stream")
            self.started = True
            self.tokens(msg.get("usage"))
            return {"choices": [], "usage": dict(self.normalized)}
        if not self.started:
            raise ProviderFailure("invalid_stream")
        if kind == "message_stop":
            if not self.final or self.block is not None:
                raise ProviderFailure("incomplete_stream")
            return b"[DONE]"
        if self.final:
            raise ProviderFailure("invalid_stream")
        index = packet.get("index")
        text, reason = "", None
        if kind == "content_block_start":
            content = packet.get("content_block")
            if (type(index) is not int or index != self.next_index or self.block is not None
                    or not isinstance(content, dict) or content.get("type") != "text"):
                raise ProviderFailure("invalid_stream")
            self.block = index
            text = content.get("text")
        elif kind == "content_block_delta":
            delta = packet.get("delta")
            if (type(index) is not int or self.block != index or not isinstance(delta, dict)
                    or delta.get("type") != "text_delta"):
                raise ProviderFailure("invalid_stream")
            text = delta.get("text")
        elif kind == "content_block_stop":
            if type(index) is not int or self.block != index:
                raise ProviderFailure("invalid_stream")
            self.block = None
            self.next_index += 1
            return None
        elif kind == "message_delta":
            delta = packet.get("delta")
            if self.block is not None or not isinstance(delta, dict):
                raise ProviderFailure("invalid_stream")
            stop = delta.get("stop_reason")
            if not isinstance(stop, str):
                raise ProviderFailure("invalid_stream")
            reason = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length",
                      "model_context_window_exceeded": "length", "refusal": "refusal"}.get(stop)
            if reason is None:
                raise ProviderFailure("incomplete_response")
            self.final = True
            self.tokens(packet.get("usage"), final=True)
        else:
            # Unknown event types do not supply a terminal signal or any output.
            return None
        if not isinstance(text, str):
            raise ProviderFailure("invalid_stream")
        return {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": reason}],
                "usage": dict(self.normalized)}


class Anthropic(ChatCompletions):
    endpoint = "/messages"
    default_profile = Profile(frozenset(CAPABILITIES), 65536, 2048, 131072, 2, 100)

    def __init__(self, timeout):
        cfg, self.paid_caps = fixed_provider_config("Anthropic", "https://api.anthropic.com/v1", timeout)
        super().__init__(cfg)

    def request_headers(self):
        return {"x-api-key": self.config.key, "anthropic-version": "2023-06-01",
                "Content-Type": "application/json", "Accept": "text/event-stream"}

    def request_payload(self, messages, output_tokens):
        system, turns = [], []
        for row in messages:
            role, content = row["role"], row["content"]
            if not isinstance(content, str) or role not in {"system", "user", "assistant"}:
                raise ProviderFailure("provider_unsupported_capability")
            if role == "system":
                system.append(content)
            else:
                turns.append({"role": role, "content": content})
        if not turns or turns[0]["role"] != "user":
            raise ProviderFailure("provider_request_rejected")
        payload = {"model": self.model, "messages": turns, "stream": True,
                   "max_tokens": self.default_profile.output_tokens if output_tokens is None else output_tokens}
        if system:
            payload["system"] = "\n\n".join(system)
        return payload

    def stream_decoder(self, control):
        return AnthropicEvents()

    def stream(self, messages, control):
        if reason := configuration_failure(self):
            raise ProviderFailure(reason)
        yield from super().stream(messages, control)


class LocalOnly:
    name = "Offline"
    model = "Local only"
    timeout = 30
    demo = False
    configured = False
    offline = True

    def stream(self, messages, control):
        raise ProviderFailure("offline_mode")


class InvalidProfile:
    name = "Invalid configuration"
    model = ""
    timeout = 30
    demo = False
    configured = False
    configuration_error = True

    def stream(self, messages, control):
        raise ProviderFailure("invalid_provider_configuration")

def configured_provider():
    try:
        timeout = Config.load().timeout
        selected = os.getenv("MY_AGENT_PROVIDER", "Gemini").strip().lower()
        if selected == "gemini":
            return Gemini(timeout)
        if selected in ("groq", "groqcloud"):
            return GroqFree(timeout)
        if selected == "openai":
            return OpenAI(timeout)
        if selected == "anthropic":
            return Anthropic(timeout)
        if selected == "offline":
            return LocalOnly()
        raise ValueError("invalid_provider_configuration")
    except ValueError:
        return InvalidProfile()


def configured_provider_options(active):
    try:
        timeout = Config.load().timeout if isinstance(active, InvalidProfile) else active.timeout
    except ValueError:
        return ()
    options = []
    for factory in (Gemini, GroqFree, OpenAI, Anthropic):
        try:
            provider = active if isinstance(active, factory) else factory(timeout)
        except ValueError:
            continue
        if provider.configured:
            options.append(provider)
    return (*options, active if isinstance(active, LocalOnly) else LocalOnly())


class ProviderRouter:
    def __init__(self, provider, options=()):
        self.provider = provider
        self.options = {option.name: option for option in options if option.configured or isinstance(option, LocalOnly)}
        self.state = self.initial_state(provider)
        self.profiles = load_profiles()
        self.lock = threading.Lock()

    @staticmethod
    def initial_state(provider):
        if isinstance(provider, LocalOnly):
            return "LOCAL ONLY"
        if getattr(provider, "configuration_error", False):
            return "ERROR"
        if provider.demo:
            return "DEMO / MOCK"
        return "DISCONNECTED" if provider.configured else "NOT CONFIGURED"

    @staticmethod
    def profile(provider):
        result = {"provider": provider.name, "model": provider.model}
        if getattr(provider, "api_mode", CHAT) == RESPONSES:
            result["endpoint"] = RESPONSES
        return result

    def select(self, name):
        with self.lock:
            previous = self.provider
            target = self.options.get(name)
            if target is not None and target is not previous:
                self.provider = target
                self.state = self.initial_state(target)
            return previous, target

    def status(self, *, include_options=False):
        with self.lock:
            result = dict(self.profile(self.provider), state=self.state)
            if getattr(self.provider, "paid_caps", None) is not None:
                result["paid"] = True
            if getattr(self.provider, "native_calculator", False):
                profile = self.model_profile(self.provider)
                if profile is not None and "structured" in profile.capabilities:
                    result["openai_calculator_tool"] = True
            if include_options:
                result["available"] = [self.profile(provider) for provider in self.options.values()]
                result["vision_available"] = (self.vision_profile(self.provider) is not None
                                              and self.availability(self.provider) == "configured_unprobed")
            if isinstance(self.provider,GroqFree):
                result.update(usage=self.provider.metrics.copy(),quota_stop=self.provider.marker.exists())
            return result

    def model_profile(self, provider):
        profile = self.profiles.get((provider.name, provider.model))
        if profile is None and isinstance(provider, (OpenAI, Anthropic)) and provider.configured:
            return provider.default_profile
        return profile

    def vision_profile(self, provider):
        if (isinstance(provider, OpenAI) and provider.configured
                and not getattr(provider, "model_retired", False) and getattr(provider, "api_mode", CHAT) == CHAT):
            profile = self.model_profile(provider)
            if profile and VISION_CAPABILITY in profile.capabilities:
                return profile

    @staticmethod
    def availability(provider):
        if isinstance(provider, LocalOnly):
            return "local_only"
        if configuration_failure(provider):
            return "not_configured"
        if isinstance(provider, GroqFree):
            if not provider.confirmed:
                return "free_plan_unconfirmed"
            if provider.marker.exists():
                return "quota_stopped"
        if monotonic() < getattr(provider, "_auth_retry_after", 0):
            return "auth_cooldown"
        if monotonic() < getattr(provider, "_quota_retry_after", 0):
            return "quota_cooldown"
        return "configured_unprobed"

    def recommend(self, complexity, capabilities, calls, size, output_tokens):
        with self.lock:
            active = self.provider
            options = self.options | {active.name: active}
        candidates = []
        ranked = []
        for provider in options.values():
            profile = self.model_profile(provider)
            availability = self.availability(provider)
            reasons = []
            if calls and availability != "configured_unprobed":
                reasons.append(availability)
            if not calls:
                reasons.append("local_processing")
            elif profile is None:
                reasons.append("profile_missing")
            else:
                if not profile.capabilities.issuperset(capabilities):
                    reasons.append("capability")
                if size > profile.context_bytes or size * calls > profile.turn_bytes:
                    reasons.append("context_budget")
                if calls > profile.calls:
                    reasons.append("call_budget")
                if output_tokens > profile.output_tokens:
                    reasons.append("output_budget")
                if isinstance(provider, GroqFree) and not provider.quota_fits(
                        size * calls, output_tokens * calls, calls):
                    reasons.append("recent_quota_budget")
            candidate = self.profile(provider) | {"availability": availability, "excluded_by": reasons}
            candidates.append(candidate)
            if not reasons:
                ranked.append((profile.priority, provider is not active, provider.name, candidate))
        selected = min(ranked)[-1] if ranked else None
        return {"complexity": complexity, "required_capabilities": capabilities,
                "estimated_calls_upper_bound": calls, "estimated_context_bytes_per_call": size,
                "requested_output_tokens_per_call": output_tokens,
                "active": self.profile(active), "candidates": candidates,
                "recommended": self.profile(options[selected["provider"]]) if selected else None,
                "decision": "local" if not calls else "recommend" if selected else "no_eligible_profile"}

    def record(self, provider, success, reason=None):
        with self.lock:
            if self.provider is provider and not provider.demo:
                if success:
                    self.state = "CONNECTED"
                elif getattr(provider, "paid_caps", None) is not None:
                    self.state = {
                        "provider_auth": "AUTHENTICATION FAILED",
                        "provider_quota": "RATE OR QUOTA LIMITED",
                        "provider_rate_limit": "RATE LIMITED",
                        "provider_quota_exhausted": "PROVIDER BUDGET EXHAUSTED",
                        "research_quota": "RATE OR QUOTA LIMITED",
                        "provider_unavailable": "TEMPORARILY UNAVAILABLE",
                        "paid_request_budget": "REQUEST BUDGET EXHAUSTED",
                        "provider_declined": "REQUEST DECLINED",
                        "provider_unsupported_capability": "UNSUPPORTED INPUT",
                        "provider_request_rejected": "REQUEST REJECTED",
                    }.get(reason, "ERROR")
                else:
                    self.state = "ERROR"
