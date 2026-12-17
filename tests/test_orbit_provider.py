"""Frozen provider contracts: fake HTTP only, synthetic credentials."""
import json

import pytest

from app.conversation import providers
from app.conversation.providers import Control, ProviderFailure
from test_owner_auth import service  # noqa: F401
from test_openai_provider import openai, wire  # noqa: F401


def event(kind, **fields):
    return b"data: " + json.dumps({"type": kind, **fields}).encode() + b"\n\n"


NATIVE = (
    event("message_start", message={"usage": {"input_tokens": 11, "output_tokens": 1,
                                             "cache_read_input_tokens": 5}})
    + event("content_block_start", index=0, content_block={"type": "text", "text": ""})
    + event("content_block_delta", index=0, delta={"type": "text_delta", "text": "বাংলা fixture"})
    + event("content_block_stop", index=0)
    + event("message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 7})
    + event("message_stop")
)


def settings(monkeypatch, name):
    monkeypatch.setenv("MY_AGENT_PROVIDER", name)
    for var, value in {"PAID_CONFIRMED": "yes", "MODEL": "fixture-text-01",
                       "REQUESTS_PER_DAY": "2", "REQUESTS_PER_MONTH": "3"}.items():
        monkeypatch.setenv(f"SORA_{name.upper()}_{var}", value)
    monkeypatch.setenv(name.upper() + "_API_KEY", "synthetic-orbit-placeholder")


def test_paid_openai_enabled_without_free_confirmation(monkeypatch, wire):
    settings(monkeypatch, "OpenAI")
    monkeypatch.delenv("SORA_OPENAI_FREE_CONFIRMED", raising=False)
    p = providers.configured_provider()
    assert p.name == "OpenAI" and p.configured
    with pytest.raises(ProviderFailure, match="^paid_budget_unavailable$"):
        list(p.stream([], Control(2)))
    assert wire.requests == []


def test_native_fixed_destination_system_and_reported_usage(monkeypatch, wire):
    settings(monkeypatch, "Anthropic")
    p = providers.configured_provider()
    assert p.name == "Anthropic" and p.configured
    c = Control(2)
    reservations = []
    c.reserve_paid = lambda name, caps: reservations.append((name, caps)) or True
    wire.payload = NATIVE
    assert list(p.stream([{"role": "user", "text": "Explain a prism."}], c)) == ["বাংলা fixture"]
    assert wire.connections == [("api.anthropic.com", None)]
    method, url, body, headers = wire.requests[0]
    assert (method, url) == ("POST", "/v1/messages")
    assert body["system"] and all(row["role"] in {"user", "assistant"} for row in body["messages"])
    assert body["max_tokens"] == 2048 and "stream_options" not in body and "store" not in body
    assert headers["anthropic-version"] == "2023-06-01" and "Authorization" not in headers
    assert c.attempts[0].tokens == {"prompt_tokens": 16, "completion_tokens": 7,
                                    "total_tokens": 23, "cached_input_tokens": 5}
    assert reservations == [("Anthropic", (2, 3))]
    assert wire.response.closed


@pytest.mark.parametrize(("stream", "reason"), [
    (NATIVE.rsplit(b"data:", 1)[0], "incomplete_stream"),
    (event("error", error={"type": "overloaded_error", "message": "private body"}), "provider_unavailable"),
    (NATIVE.replace(b'"end_turn"', b'"max_tokens"'), "incomplete_response"),
    (NATIVE.replace(b'"end_turn"', b'"refusal"'), "provider_declined"),
    (NATIVE.replace(b"text_delta", b"input_json_delta"), "invalid_stream"),
    (NATIVE.replace(b'message_start', b'future_event', 1), "invalid_stream"),
])
def test_native_failures_never_report_success(monkeypatch, wire, stream, reason):
    settings(monkeypatch, "Anthropic")
    c = Control(2)
    c.reserve_paid = lambda *unused: True
    wire.payload = stream
    with pytest.raises(ProviderFailure, match=f"^{reason}$"):
        list(providers.configured_provider().stream([{"role": "user", "text": "Fixture question."}], c))
    assert len(wire.requests) == 1 and wire.response.closed and not c.attempts[0].success


@pytest.mark.parametrize("name", ["OpenAI", "Anthropic"])
@pytest.mark.parametrize("flags", [
    {"PAID_CONFIRMED": "maybe"}, {"REQUESTS_PER_DAY": "0"}, {"REQUESTS_PER_DAY": "02"},
    {"REQUESTS_PER_DAY": "4"}, {"REQUESTS_PER_MONTH": "10001"}, {"MODEL": "https://fixture.invalid"},
])
def test_paid_invalid_config_is_rejected_before_network(monkeypatch, wire, name, flags):
    settings(monkeypatch, name)
    for key, value in flags.items():
        monkeypatch.setenv("SORA_" + name.upper() + "_" + key, value)
    assert isinstance(providers.configured_provider(), providers.InvalidProfile)
    assert not wire.connections


@pytest.mark.parametrize(("status", "reason"), [
    (302, "provider_http_error"), (400, "provider_request_rejected"), (401, "provider_auth"),
    (403, "provider_auth"), (404, "provider_request_rejected"), (413, "provider_request_rejected"),
    (429, "provider_quota"), (500, "provider_unavailable"), (503, "provider_unavailable"),
    (529, "provider_unavailable"),
])
def test_native_http_failures_do_not_expose_body_or_retry(monkeypatch, wire, status, reason):
    settings(monkeypatch, "Anthropic")
    control = Control(2)
    control.reserve_paid = lambda *unused: True
    wire.status, wire.payload = status, b"upstream-private-error"
    with pytest.raises(ProviderFailure, match=f"^{reason}$"):
        list(providers.configured_provider().stream([{"role": "user", "text": "Fixture"}], control))
    assert wire.response.closed and len(wire.requests) == 1


def test_persistent_paid_reservations_concurrency_restart_and_utc_windows(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from app.conversation.store import Store

    path = tmp_path / "paid.sqlite3"
    store = Store(path)
    monday = "2026-12-21"
    with ThreadPoolExecutor(max_workers=8) as executor:
        outcomes = list(executor.map(lambda _: store.reserve_paid_request("OpenAI", (2, 3), day=monday), range(8)))
    assert sum(outcomes) == 2
    store = Store(path)
    assert not store.reserve_paid_request("OpenAI", (2, 3), day=monday)
    assert not store.reserve_paid_request("OpenAI", (2, 3), day="2026-12-20")
    assert store.reserve_paid_request("OpenAI", (2, 3), day="2026-12-22")
    assert not store.reserve_paid_request("OpenAI", (2, 3), day="2026-12-30")
    assert store.reserve_paid_request("Anthropic", (1, 1), day=monday)
    assert store.reserve_paid_request("OpenAI", (2, 3), day="2027-01-01")


@pytest.mark.parametrize(("name", "question"), [
    ("OpenAI", "Explain how a prism works."),
    ("Anthropic", "পাইথনে ইনপুট আর সংখ্যার পার্থক্য কী?"),
    ("Anthropic", "Python functionটা explain করো।"),
])
def test_owner_http_approval_idempotency_usage_and_budget(monkeypatch, service, wire, name, question):
    from uuid import uuid4

    from test_owner_auth import PASSWORD
    from test_openai_provider import COMPLETE

    settings(monkeypatch, name)
    wire.payload = NATIVE if name == "Anthropic" else COMPLETE
    provider = providers.configured_provider()
    server, _, req = service(provider=provider, options=(provider,))
    _, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    store = server.engine.store
    chat = store.create()["id"]
    route = f"conversations/{chat}/messages"
    data = {"text": question, "request_id": str(uuid4())}
    for fields, code in [({}, "context_approval_required"), ({"approved_context": True}, "provider_approval_required"),
                         ({"approved_context": True, "approved_provider": name}, "model_approval_required"),
                         ({"approved_context": True, "approved_provider": name,
                           "approved_model": "wrong"}, "provider_changed")]:
        result = req("POST", route, data | fields, cookie)
        assert json.loads(result[2])["error"] == code
    assert wire.requests == []
    data |= {"approved_context": True, "approved_provider": name, "approved_model": provider.model}

    def submit(body):
        result = req("POST", route, body, cookie)
        assert result[0] == 202
        mid = json.loads(result[2])["id"]
        req("GET", f"messages/{mid}/events", cookie=cookie)
        return mid

    mid = submit(data)
    assert store.message(mid)["state"] == "completed"
    assert submit(data) == mid and len(wire.requests) == 1
    submit(data | {"request_id": str(uuid4())})
    error = store.message(submit(data | {"request_id": str(uuid4())}))
    assert error["state"] == "failed" and error["error"] == "paid_request_budget"
    assert "No request" not in error["text"] or len(wire.requests) == 2
    assert len(wire.requests) == 2
    status = json.loads(req("GET", "provider", cookie=cookie)[2])
    assert status["state"] == "REQUEST BUDGET EXHAUSTED" and status["paid_budget"] == {
        "daily_remaining": 0, "monthly_remaining": 1}
    with store.tx(False) as db:
        counts = db.execute("SELECT count(*) FROM model_usage").fetchone()[0]
        assert counts == 2


def test_openai_explicit_legacy_parameter_contract(monkeypatch, wire):
    settings(monkeypatch, "OpenAI")
    monkeypatch.setenv("SORA_OPENAI_CHAT_SCHEMA", "legacy-system")
    c = Control(2)
    c.reserve_paid = lambda *unused: True
    assert list(providers.configured_provider().stream([{"role": "user", "text": "fixture"}], c))
    body = wire.requests[0][2]
    assert body["messages"][0]["role"] == "system" and body["max_tokens"] == 2048
    assert "max_completion_tokens" not in body
    monkeypatch.setenv("SORA_OPENAI_CHAT_SCHEMA", "unspecified")
    assert isinstance(providers.configured_provider(), providers.InvalidProfile)


def test_local_only_restores_no_egress_local_operations(monkeypatch, service, wire):
    from uuid import uuid4
    from test_owner_auth import PASSWORD

    monkeypatch.setenv("MY_AGENT_PROVIDER", "Offline")
    offline = providers.configured_provider()
    assert isinstance(offline, providers.LocalOnly)
    server, _, req = service(provider=offline, options=providers.configured_provider_options(offline))
    _, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    assert json.loads(req("GET", "provider", cookie=cookie)[2])["state"] == "LOCAL ONLY"
    chat = server.engine.store.create()["id"]
    route = f"conversations/{chat}/messages"
    question = {"text": "Explain recursion.", "request_id": str(uuid4())}
    assert json.loads(req("POST", route, question, cookie)[2])["error"] == "offline_mode"
    result = req("POST", route, {"text": "ধন্যবাদ", "request_id": str(uuid4())}, cookie)
    assert result[0] == 202
    mid = json.loads(result[2])["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    assert server.engine.store.message(mid)["text"] == "You're welcome."
    assert not wire.requests
