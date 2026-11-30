"""OpenAI-compatible text-only streaming. No redirects, tools or provider error bodies."""
import http.client
import json
import math
import os
import re
from pathlib import Path
import socket
import threading
from dataclasses import dataclass, field
from typing import Protocol, Iterator
from urllib.parse import urlsplit

from .instructions import wire_messages
from .usage import Attempt, monotonic, utc

class ProviderFailure(Exception):
    pass

class AIProvider(Protocol):
    name: str
    model: str
    timeout: float
    configured: bool
    demo: bool
    def stream(self, messages: list[dict], control: "Control") -> Iterator[str]: ...

class Control:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.connection = None
        self.attempts = []
        self.category = "conversation"
        self.memory = ""
        self.knowledge = ""
        self.skill_references = None
        self.on_attempt = None
        self.reason = None

    def stop(self, reason):
        with self.lock:
            if self.reason:
                return
            self.reason = reason
            self.event.set()
            conn = self.connection
            if conn and conn.sock:
                try:
                    conn.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def check(self):
        if self.event.is_set():
            raise ProviderFailure(self.reason)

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

class ChatCompletions:
    demo=False
    def __init__(self, config):
        self.config=config
        self.name,self.model,self.timeout=config.name,config.model,config.timeout
        self.configured=bool(config.base and config.key and config.model)

    def stream(self,messages,control):
        u=urlsplit(self.config.base)
        transport=http.client.HTTPSConnection if u.scheme=="https" else http.client.HTTPConnection
        conn=transport(u.hostname,u.port,timeout=self.timeout)
        with control.lock:
            control.connection=conn
        attempt = None
        consumer_seconds = 0.0
        try:
            control.check()
            if monotonic() < getattr(self, "_auth_retry_after", 0):
                raise ProviderFailure("provider_auth")
            assembled = wire_messages(
                messages, control.memory, control.knowledge, references=control.skill_references
            )
            payload = dict(model=self.model, messages=assembled, stream=True)
            if self.name == "Gemini":
                payload["stream_options"] = {"include_usage": True}
            body = json.dumps(payload).encode()
            attempt = Attempt(context_messages=len(assembled),
                              context_chars=sum(len(row["content"]) for row in assembled))
            attempt.category = control.category
            control.attempts.append(attempt)
            if control.on_attempt is not None:
                control.on_attempt(attempt, len(control.attempts) - 1)
            attempt.clock = monotonic()
            conn.request("POST",u.path.rstrip("/")+"/chat/completions",
                         body,
                         {"Authorization":"Bearer "+self.config.key,"Content-Type":"application/json","Accept":"text/event-stream"})
            response=conn.getresponse()
            if hasattr(self,"observe_headers"):
                self.observe_headers(response)
            if response.status in (401, 403):
                self._auth_retry_after = monotonic() + 30
            if response.status!=200:
                raise ProviderFailure("provider_auth" if response.status in (401,403) else "provider_http_error")
            if response.headers.get_content_type()!="text/event-stream":
                raise ProviderFailure("invalid_stream")
            finished=False
            total=0
            while True:
                control.check()
                raw=response.readline(65537)
                total+=len(raw)
                if not raw or len(raw)>65536 or total>4000000:
                    raise ProviderFailure("incomplete_stream")
                if not raw.startswith(b"data:"):
                    continue
                data=raw[5:].strip()
                if data==b"[DONE]":
                    if not finished:
                        raise ProviderFailure("incomplete_stream")
                    attempt.success = True
                    return
                packet=json.loads(data)
                attempt.observe(packet)
                if hasattr(self,"observe_usage"):
                    self.observe_usage(packet)
                if "error" in packet:
                    raise ProviderFailure("provider_error")
                for choice in packet["choices"]:
                    if choice.get("index",0)!=0:
                        continue
                    reason=choice.get("finish_reason")
                    if reason is not None:
                        if reason!="stop":
                            raise ProviderFailure("incomplete_response")
                        finished=True
                    text=choice["delta"].get("content")
                    if text:
                        if not isinstance(text,str):
                            raise ProviderFailure("invalid_stream")
                        if attempt.first_ms is None:
                            attempt.first_ms = (monotonic() - attempt.clock) * 1000
                        paused = monotonic()
                        try:
                            yield text
                        finally:
                            consumer_seconds += monotonic() - paused
        except TimeoutError:
            raise ProviderFailure("provider_timeout") from None
        finally:
            conn.close()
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

    def stream(self,messages,control):
        if not self.confirmed:
            raise ProviderFailure("confirm_free_plan")
        with self.lock:
            if self.marker.exists():
                raise ProviderFailure("groq_quota_stop")
            yield from super().stream(messages,control)

    def observe_headers(self,response):
        for name in ("x-ratelimit-remaining-requests","x-ratelimit-remaining-tokens","retry-after"):
            value=response.getheader(name)
            self.metrics[name]=int(value) if value and value.isascii() and value.isdigit() and len(value)<12 else None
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
        selected = os.getenv("MY_AGENT_PROVIDER", "GroqCloud").strip().lower()
        if selected == "gemini":
            return Gemini(timeout)
        if selected in ("groq", "groqcloud"):
            return GroqFree(timeout)
        raise ValueError("invalid_provider_configuration")
    except ValueError:
        return InvalidProfile()

class ProviderRouter:
    def __init__(self,provider):
        self.provider=provider
        self.state="DEMO / MOCK" if provider.demo else ("DISCONNECTED" if provider.configured else "NOT CONFIGURED")
        if getattr(provider,"configuration_error",False):
            self.state="ERROR"
        self.lock=threading.Lock()

    def status(self):
        with self.lock:
            result=dict(provider=self.provider.name,model=self.provider.model,state=self.state)
            if isinstance(self.provider,GroqFree):
                result.update(usage=self.provider.metrics.copy(),quota_stop=self.provider.marker.exists())
            return result
    def record(self,success):
        with self.lock:
            if not self.provider.demo:
                self.state="CONNECTED" if success else "ERROR"
