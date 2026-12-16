"""OpenAI-compatible streaming. No redirects, tools or provider error bodies."""
import base64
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
from .instructions import wire_messages
from .usage import Attempt, monotonic, utc
from .routing import CAPABILITIES, VISION_CAPABILITY, Profile, load_profiles, prompt_size

class ProviderFailure(Exception):
    pass

def configuration_failure(provider):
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

def completion_packet(data):
    try:
        packet = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                            parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise ProviderFailure("invalid_stream") from None
    if not isinstance(packet, dict):
        raise ProviderFailure("invalid_stream")
    if "error" in packet:
        raise ProviderFailure("provider_error")
    if not isinstance(packet.get("choices"), list):
        raise ProviderFailure("invalid_stream")
    return packet


class ChatCompletions:
    demo=False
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
            payload = self.request_payload(assembled, control.max_output_tokens)
            body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            # Evaluation-only preflight receives the exact serialized body.
            # Denial precedes DNS, opening a socket, and attempt telemetry.
            if preflight := getattr(control, "preflight_payload", None):
                preflight(self.config.base, body)
                control.check()
            conn = transport(u.hostname, u.port, timeout=self.timeout)
            conn._create_connection = control.connect
            attempt = Attempt(context_messages=len(assembled),
                              context_chars=sum(len(value) if isinstance(value, str) else len(
                                  json.dumps(value, separators=(",", ":"), ensure_ascii=False))
                                  for value in (row["content"] for row in assembled)))
            attempt.category = control.category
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
            conn.request("POST",u.path.rstrip("/")+"/chat/completions",
                         body,
                         {"Authorization":"Bearer "+self.config.key,"Content-Type":"application/json","Accept":"text/event-stream"})
            response = conn.getresponse()
            watchdog.set()
            control.check()
            if hasattr(self,"observe_headers"):
                self.observe_headers(response)
            if response.status in (401, 403):
                self._auth_retry_after = monotonic() + 30
            if response.status == 429:
                self._quota_retry_after = monotonic() + 30
                raise ProviderFailure("research_quota" if control.category == "deep research" else "provider_quota")
            if response.status!=200:
                raise ProviderFailure("provider_auth" if response.status in (401,403) else "provider_http_error")
            if response.headers.get_content_type()!="text/event-stream":
                raise ProviderFailure("invalid_stream")
            finished=False
            total=0
            fields = bytearray()
            phase = "first_byte"
            while True:
                control.check()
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
                data = fields.strip()
                fields.clear()
                if not data:
                    continue
                if data==b"[DONE]":
                    if not finished:
                        raise ProviderFailure("incomplete_stream")
                    if attempt.first_ms is None:
                        raise ProviderFailure("empty_response")
                    attempt.success = True
                    return
                packet = completion_packet(data)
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
                    if reason not in (None, "stop", "length"):
                        raise ProviderFailure("incomplete_response")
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
            if attempt is not None:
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


class OpenAI(ChatCompletions):
    """Opt-in Chat Completions at the fixed OpenAI API origin."""

    # Conservative SORA limits, not claims about model capabilities or quota.
    default_profile = Profile(frozenset(CAPABILITIES), 65536, 2048, 131072, 2, 100)

    def __init__(self, timeout):
        model = key = ""
        if os.getenv("SORA_OPENAI_FREE_CONFIRMED") == "yes":
            model = os.getenv("SORA_OPENAI_MODEL", "")
            key = os.getenv("OPENAI_API_KEY", "")
            if (model and (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,159}", model)
                           or model.lower().startswith("sk-") or model == key)
                    or any(not 33 <= ord(c) <= 126 for c in key)):
                raise ValueError("invalid_provider_configuration")
        super().__init__(Config("OpenAI", model, "https://api.openai.com/v1", key, timeout))

    @staticmethod
    def prompt_size(prompt):
        # The serialized role changes by exactly three ASCII bytes per system row.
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
        # Retain SORA's reviewed instructions in the modern OpenAI instruction role.
        messages = [dict(row, role="developer") if row["role"] == "system" else row for row in messages]
        return dict(model=self.model, messages=messages, stream=True, store=False,
                    max_completion_tokens=(self.default_profile.output_tokens if output_tokens is None
                                           else output_tokens),
                    stream_options={"include_usage": True})

    def stream(self, messages, control):
        if reason := configuration_failure(self):
            raise ProviderFailure(reason)
        yield from super().stream(messages, control)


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
        raise ValueError("invalid_provider_configuration")
    except ValueError:
        return InvalidProfile()


def configured_provider_options(active):
    try:
        timeout = Config.load().timeout if isinstance(active, InvalidProfile) else active.timeout
    except ValueError:
        return ()
    options = []
    for factory in (Gemini, GroqFree, OpenAI):
        try:
            provider = active if isinstance(active, factory) else factory(timeout)
        except ValueError:
            continue
        if provider.configured:
            options.append(provider)
    return options


class ProviderRouter:
    def __init__(self, provider, options=()):
        self.provider = provider
        self.options = {option.name: option for option in options if option.configured}
        self.state = self.initial_state(provider)
        self.profiles = load_profiles()
        self.lock = threading.Lock()

    @staticmethod
    def initial_state(provider):
        if getattr(provider, "configuration_error", False):
            return "ERROR"
        if provider.demo:
            return "DEMO / MOCK"
        return "DISCONNECTED" if provider.configured else "NOT CONFIGURED"

    @staticmethod
    def profile(provider):
        return {"provider": provider.name, "model": provider.model}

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
            if include_options:
                result["available"] = [self.profile(provider) for provider in self.options.values()]
                result["vision_available"] = (self.vision_profile(self.provider) is not None
                                              and self.availability(self.provider) == "configured_unprobed")
            if isinstance(self.provider,GroqFree):
                result.update(usage=self.provider.metrics.copy(),quota_stop=self.provider.marker.exists())
            return result

    def model_profile(self, provider):
        profile = self.profiles.get((provider.name, provider.model))
        if profile is None and isinstance(provider, OpenAI) and provider.configured:
            return provider.default_profile
        return profile

    def vision_profile(self, provider):
        if isinstance(provider, OpenAI) and provider.configured:
            profile = self.model_profile(provider)
            if profile and VISION_CAPABILITY in profile.capabilities:
                return profile

    @staticmethod
    def availability(provider):
        if not provider.configured or getattr(provider, "configuration_error", False):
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

    def record(self, provider, success):
        with self.lock:
            if self.provider is provider and not provider.demo:
                self.state="CONNECTED" if success else "ERROR"
