"""Offline OpenAI contracts with a scripted response and real local admission."""
from email.message import Message
import io
import json
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.conversation import providers
from app.conversation.providers import Control, OpenAI, ProviderFailure, ProviderRouter
from test_owner_auth import GeminiFixture, PASSWORD, service  # noqa: F401

MODEL = "fixture-modern-chat"
PLACEHOLDER = "local-wire-fixture-placeholder"


def sse(**packet):
    return b"data: " + json.dumps(packet).encode() + b"\n\n"


COMPLETE = (
    sse(choices=[{"index": 0, "delta": {"role": "assistant", "content": "Fixture reply."},
                  "finish_reason": None}])
    + sse(choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}])
    + sse(choices=[], usage={"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19,
                             "completion_tokens_details": {"reasoning_tokens": 3}})
    + b"data: [DONE]\n\n"
)


@pytest.fixture
def openai(monkeypatch):
    monkeypatch.setenv("MY_AGENT_PROVIDER", "OpenAI")
    monkeypatch.setenv("SORA_OPENAI_FREE_CONFIRMED", "yes")
    monkeypatch.setenv("SORA_OPENAI_MODEL", MODEL)
    monkeypatch.setenv("OPENAI_API_KEY", PLACEHOLDER)
    monkeypatch.delenv("SORA_MODEL_PROFILES", raising=False)
    return providers.configured_provider()


@pytest.fixture
def wire(monkeypatch):
    captured = SimpleNamespace(requests=[], connections=[], status=200, payload=COMPLETE, payloads=[], response=None, on_readline=None)

    class Response(io.BytesIO):
        def __init__(self):
            super().__init__(captured.payloads.pop(0) if captured.payloads else captured.payload)
            self.status = captured.status
            self.headers = Message()
            self.headers["Content-Type"] = "text/event-stream"
            self.headers["Location"] = "https://fixture.invalid/never-follow"

        def readline(self, size=-1):
            data = super().readline(size)
            if captured.on_readline is not None:
                captured.on_readline(data)
            return data

    class Connection:
        def __init__(self, hostname, port, *, timeout):
            captured.connections.append((hostname, port))
            self.sock = None

        def connect(self):
            pass

        def request(self, method, path, body, headers):
            captured.requests.append((method, path, json.loads(body), headers))

        def getresponse(self):
            captured.response = Response()
            return captured.response

        def close(self):
            pass

    monkeypatch.setattr(providers.http.client, "HTTPSConnection", Connection)
    return captured


def test_opt_in_default_and_missing_configuration(monkeypatch, openai, wire):
    assert openai.configured and isinstance(openai, OpenAI)
    monkeypatch.delenv("SORA_OPENAI_FREE_CONFIRMED")
    disabled = providers.configured_provider()
    assert disabled.name == "OpenAI" and not disabled.configured
    assert "OpenAI" not in [p.name for p in providers.configured_provider_options(disabled)]
    monkeypatch.setenv("SORA_OPENAI_FREE_CONFIRMED", "yes")
    monkeypatch.delenv("OPENAI_API_KEY")
    missing = providers.configured_provider()
    assert not missing.configured
    for adapter in (disabled, missing):
        with pytest.raises(ProviderFailure, match="^provider_not_configured$"):
            list(adapter.stream([], Control(2)))
    monkeypatch.setenv("SORA_OPENAI_MODEL", "https://fixture.invalid/escape")
    assert isinstance(providers.configured_provider(), providers.InvalidProfile)
    monkeypatch.delenv("MY_AGENT_PROVIDER")
    assert providers.configured_provider().name == "Gemini"
    assert not wire.connections


def test_openai_wire_stream_usage_and_exact_message_bytes(openai, wire, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://fixture.invalid/never-use")
    control = Control(2)
    control.max_output_tokens = 301
    control.prompt = SimpleNamespace(messages=[{"role": "system", "content": "Reviewed instruction."},
                                              {"role": "user", "content": "বাংলা input"}])
    assert list(openai.stream([], control)) == ["Fixture reply."]
    assert wire.connections == [("api.openai.com", None)]
    (method, path, body, headers), = wire.requests
    assert (method, path) == ("POST", "/v1/chat/completions")
    assert body == {
        "model": MODEL, "messages": [{"role": "developer", "content": "Reviewed instruction."},
                                    {"role": "user", "content": "বাংলা input"}],
        "stream": True, "store": False, "stream_options": {"include_usage": True},
        "max_completion_tokens": 301,
    }
    assert openai.prompt_size(control.prompt) == len(
        json.dumps(body["messages"], separators=(",", ":"), ensure_ascii=False).encode())
    assert headers["Authorization"] == "Bearer " + PLACEHOLDER
    assert PLACEHOLDER not in repr(openai.config) and PLACEHOLDER not in json.dumps(body)
    attempt, = control.attempts
    assert attempt.success and attempt.finished and attempt.first_ms is not None
    assert attempt.tokens == {"prompt_tokens": 12, "completion_tokens": 7,
                              "total_tokens": 19, "thinking_tokens": 3}
    assert wire.response.closed


@pytest.mark.parametrize(("status", "error", "cooldown"), [
    (307, "provider_http_error", None), (401, "provider_auth", "auth_cooldown"),
    (429, "provider_quota", "quota_cooldown"),
])
def test_openai_errors_do_not_follow_redirects_retry_or_expose_body(openai, wire, status, error, cooldown):
    wire.status, wire.payload = status, b"upstream-private-error-body"
    with pytest.raises(ProviderFailure, match=f"^{error}$"):
        list(openai.stream([], Control(2)))
    assert len(wire.requests) == len(wire.connections) == 1
    assert wire.response.closed
    if cooldown:
        assert ProviderRouter.availability(openai) == cooldown
        with pytest.raises(ProviderFailure, match=f"^{error}$"):
            list(openai.stream([], Control(2)))
        assert len(wire.requests) == 1


@pytest.mark.parametrize(("payload", "error"), [
    (COMPLETE.split(b"data: [DONE]")[0], "incomplete_stream"),
    (sse(choices=[{"index": 0, "delta": {}, "finish_reason": "length"}]), "incomplete_response"),
])
def test_unfinished_openai_stream_cannot_report_success(openai, wire, payload, error):
    wire.payload = payload
    control = Control(2)
    with pytest.raises(ProviderFailure, match=f"^{error}$"):
        list(openai.stream([], control))
    attempt, = control.attempts
    assert not attempt.success and wire.response.closed and len(wire.requests) == 1


def submit(req, chat, cookie, query, **fields):
    route = f"conversations/{chat}/messages"
    return req("POST", route, {"text": query, "request_id": str(uuid4()), **fields}, cookie)


def test_preview_manual_switch_consent_and_budget(service, monkeypatch, openai, wire):
    gemini = GeminiFixture()
    profile = {"provider": "OpenAI", "model": MODEL, "capabilities": ["chat"],
               "context_bytes": 5000, "turn_bytes": 5000, "output_tokens": 256, "calls": 1, "priority": 50}
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([profile]))
    server, _, req = service(provider=gemini, options=(openai, gemini))
    _, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    status, _, preview = req("POST", "provider/recommend", {"text": "Explain a prism.",
                              "output_tokens": 256}, cookie)
    assert status == 200 and json.loads(preview)["recommended"]["provider"] == "OpenAI"
    assert server.engine.router.provider is gemini and not wire.requests
    assert req("POST", "provider", {"provider": "OpenAI"}, cookie)[0] == 200
    chat = server.engine.store.create()["id"]
    for consent, expected in [
        ({}, (403, "context_approval_required")),
        ({"approved_context": True}, (403, "provider_approval_required")),
        ({"approved_context": True, "approved_provider": "Gemini"}, (409, "provider_changed")),
    ]:
        status, _, data = submit(req, chat, cookie, "Private fixture", **consent)
        assert (status, json.loads(data)["error"]) == expected
    assert not wire.connections and gemini.calls == 0
    approved = {"approved_context": True, "approved_provider": "OpenAI"}
    status, _, data = submit(req, chat, cookie, "Explain a prism.", **approved)
    assert status == 202
    mid = json.loads(data)["id"]
    assert req("GET", f"messages/{mid}/events", cookie=cookie)[0] == 200
    assert server.engine.store.message(mid)["text"] == "Fixture reply."
    assert wire.requests[0][2]["max_completion_tokens"] == 256
    status, _, data = submit(req, chat, cookie, "Review " + "পরীক্ষা " * 330, **approved)
    assert status == 202
    mid = json.loads(data)["id"]
    assert req("GET", f"messages/{mid}/events", cookie=cookie)[0] == 200
    assert server.engine.store.message(mid)["error"] == "provider_budget_exceeded"
    assert len(wire.requests) == 1 and gemini.calls == 0


def test_cancellation_uses_existing_control_and_does_not_dispatch_alternative(service, openai, wire, monkeypatch):
    alternate = GeminiFixture()
    server, _, req = service(provider=openai, options=(openai, alternate))
    _, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    chat = server.engine.store.create()["id"]
    before_response = Event()
    original = openai.stream

    def wait(messages, control):
        iterator = original(messages, control)
        try:
            first = next(iterator)
            before_response.set()
            assert control.event.wait(2)
            control.check()
            yield first
        finally:
            iterator.close()

    monkeypatch.setattr(openai, "stream", wait)
    assert server.engine.router.model_profile(openai).output_tokens == 2048
    status, _, data = submit(req, chat, cookie, "Cancel this fixture.",
                             approved_context=True, approved_provider="OpenAI")
    assert status == 202 and before_response.wait(2)
    mid = json.loads(data)["id"]
    assert req("POST", "provider", {"provider": "Gemini"}, cookie)[0] == 200
    assert req("POST", f"messages/{mid}/cancel", {}, cookie)[0] == 200
    assert req("GET", f"messages/{mid}/events", cookie=cookie)[0] == 200
    row = server.engine.store.message(mid)
    assert (row["state"], row["text"], row["provider"], row["model"]) == ("cancelled", "", "OpenAI", MODEL)
    assert wire.requests[0][2]["max_completion_tokens"] == 2048
    assert wire.response.closed and len(wire.requests) == 1 and alternate.calls == 0
