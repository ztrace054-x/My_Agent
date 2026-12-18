"""NEXUS wire/profile and real loopback admission checks; no provider network."""
import json
from uuid import uuid4
from types import SimpleNamespace

import pytest

from app.conversation.providers import Control, OpenAI, ProviderFailure, configured_provider
from test_openai_provider import sse, wire  # noqa: F401
from test_orbit_provider import settings
from test_owner_auth import service  # noqa: F401
from test_public_intelligence import login


def config(monkeypatch, model, endpoint="chat/completions", schema="developer"):
    settings(monkeypatch, "OpenAI")
    monkeypatch.setenv("SORA_OPENAI_MODEL", model)
    monkeypatch.setenv("SORA_OPENAI_ENDPOINT", endpoint)
    monkeypatch.setenv("SORA_OPENAI_CHAT_SCHEMA", schema)
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_TOOL", "yes")
    return configured_provider()


def prompt():
    return [{"role": "system", "content": "Test only."}, {"role": "user", "content": "১২+৮"}]


@pytest.mark.parametrize(("model", "endpoint", "native"), [
    ("gpt-6-luna", "chat/completions", True),
    ("gpt-6-luna", "responses", True),
    ("gpt-6.1-terra", "chat/completions", False),
    ("gpt-6.1-terra", "responses", True),
    ("unknown-future-model", "chat/completions", False),
])
def test_exact_model_endpoint_wire(monkeypatch, model, endpoint, native):
    p = config(monkeypatch, model, endpoint)
    assert p.endpoint == "/" + endpoint
    assert p.native_calculator is native
    c = Control(2)
    c.max_output_tokens = 32
    ordinary = p.prepare_payload(prompt(), c)
    assert ordinary["store"] is False and "tools" not in ordinary and "reasoning_effort" not in ordinary
    if endpoint == "responses":
        assert ordinary["input"][0]["role"] == "developer" and ordinary["max_output_tokens"] == 32
        assert "messages" not in ordinary and "stream_options" not in ordinary
    else:
        assert ordinary["messages"][0]["role"] == "developer" and ordinary["max_completion_tokens"] == 32
        assert "input" not in ordinary and "max_output_tokens" not in ordinary
    c.native_calculation = "12+8"
    if not native:
        with pytest.raises(ProviderFailure, match="^provider_unsupported_capability$"):
            p.prepare_payload(prompt(), c)
        return
    payload = p.prepare_payload(prompt(), c)
    assert payload["parallel_tool_calls"] is False
    outer = payload["tools"][0]
    schema = outer if endpoint == "responses" else outer["function"]
    assert schema["strict"] and schema["parameters"]["properties"]["expression"]["enum"] == ["12+8"]
    assert payload.get("reasoning_effort") == ("none" if endpoint == "chat/completions" else None)


@pytest.mark.parametrize("model", ["gpt-5-nano", "gpt-5-nano-2025-08-07", "gpt-4.1-nano", "gpt-4.1-nano-2025-04-14"])
def test_retired_profiles_never_send(monkeypatch, wire, model):
    p = config(monkeypatch, model)
    with pytest.raises(ProviderFailure, match="^provider_model_retired$"):
        list(p.stream(prompt(), Control(2)))
    assert not wire.requests


@pytest.mark.parametrize(("model", "endpoint", "schema"), [
    ("unknown-future-model", "responses", "developer"),
    ("gpt-6-luna", "responses", "legacy-system"),
    ("gpt-6.1-terra", "anything-else", "developer"),
])
def test_no_unknown_destination_or_responses_compatibility_guess(monkeypatch, model, endpoint, schema):
    assert not isinstance(config(monkeypatch, model, endpoint, schema), OpenAI)


def test_responses_endpoint_confirmation_uses_server_selected_adapter(monkeypatch, wire, service):
    p = config(monkeypatch, "gpt-6.1-terra", "responses")
    server, _, req = service(provider=p)
    cookie = login(req)
    chat = server.engine.store.create()["id"]
    route = f"conversations/{chat}/messages"
    body = {"text": "/verify-calc 2+3", "request_id": str(uuid4()), "approved_context": True,
            "approved_provider": "OpenAI", "approved_model": p.model}
    assert json.loads(req("GET", "provider", cookie=cookie)[2])["endpoint"] == "responses"
    assert json.loads(req("POST", route, body, cookie)[2])["error"] == "endpoint_approval_required"
    assert json.loads(req("POST", route, body | {"approved_endpoint": "chat/completions"}, cookie)[2])["error"] == "provider_changed"
    assert not wire.requests
    assert server.engine.store.paid_budget_status("OpenAI", p.paid_caps)["daily_remaining"] == 2


def response_wire(frames):
    return b"".join(b"data: " + json.dumps(frame | {"sequence_number": index},
                ensure_ascii=False).encode() + b"\n\n" for index, frame in enumerate(frames))


def test_responses_adapter_text_and_usage_without_done_sentinel(monkeypatch, wire):
    from test_nexus_responses_stream import message_frames

    p = config(monkeypatch, "gpt-6.1-terra", "responses")
    c = Control(2)
    c.reserve_paid = lambda *args: True
    c.prompt = SimpleNamespace(messages=prompt())
    wire.payload = response_wire(message_frames())
    assert list(p.stream([], c)) == ["বাংলা ৩"]
    assert len(wire.requests) == 1 and wire.requests[0][1] == "/v1/responses"
    assert c.attempts[0].success
    assert c.attempts[0].tokens == {"prompt_tokens": 40, "completion_tokens": 21, "total_tokens": 61,
                                    "cached_input_tokens": 12, "thinking_tokens": 8}


@pytest.mark.parametrize("complete", [False, True])
def test_responses_calculator_through_authenticated_chat(monkeypatch, wire, service, complete):
    from test_nexus_responses_stream import calculator_frames

    p = config(monkeypatch, "gpt-6.1-terra", "responses")
    server, _, req = service(provider=p)
    cookie = login(req)
    store = server.engine.store
    chat = store.create()["id"]
    hid, _ = store.reserve(chat, str(uuid4()), "private-sentinel-not-in-probe", p.name, p.model)
    store.finish(hid, "completed", text="Earlier private response")
    route = f"conversations/{chat}/messages"
    draft = {"text": "/verify-calc ১+২", "request_id": str(uuid4()), "approved_context": True,
             "approved_provider": "OpenAI", "approved_model": p.model, "approved_endpoint": "responses"}
    frames = calculator_frames()
    wire.payload = response_wire(frames if complete else frames[:-1])
    status, _, body = req("POST", route, draft, cookie)
    assert status == 202
    mid = json.loads(body)["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    row = store.message(mid)
    if complete:
        assert row["state"] == "completed", row["error"]
        assert row["text"] == "OpenAI tool request verified. Local calculation: 3."
    else:
        assert row["state"] == "interrupted" and row["error"] == "incomplete_stream", row["error"]
        assert "Local calculation:" not in row["text"]
    assert json.loads(req("POST", route, draft, cookie)[2])["id"] == mid
    assert len(wire.requests) == 1
    _, path, payload, _ = wire.requests[0]
    assert path == "/v1/responses"
    assert "sentinel" not in json.dumps(payload) and "Earlier private" not in json.dumps(payload)
    assert payload["tools"][0]["parameters"]["properties"]["expression"]["enum"] == ["1+2"]


def test_responses_failed_terminal_records_reported_usage_but_does_not_complete(monkeypatch, wire):
    from test_nexus_responses_stream import creation, event, response
    p = config(monkeypatch, "gpt-6.1-terra", "responses")
    c = Control(2)
    c.reserve_paid = lambda *args: True
    c.prompt = SimpleNamespace(messages=prompt())
    wire.payload = response_wire([creation(), event("incomplete", response=response([], "incomplete",
        incomplete_details={"reason": "max_output_tokens"},
        usage={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}))])
    with pytest.raises(ProviderFailure, match="^incomplete_response$"):
        list(p.stream([], c))
    assert not c.attempts[0].success and c.attempts[0].tokens["total_tokens"] == 12


@pytest.mark.parametrize(("mime", "raw", "reason"), [
    ("application/json", b'{"error":{"code":"credit_balance_exhausted"}}', "provider_quota_exhausted"),
    ("application/json", b'{"error":{"code":"project_spend_limit_exceeded"}}', "provider_quota_exhausted"),
    ("application/json", b'{"error":{"type":"rate_limit_error","code":"slow_down"}}', "provider_rate_limit"),
    ("application/json", b'{"error":{"message":"private says insufficient_quota"}}', None),
    ("application/json", b'{"error":{"code":"slow_down","code":"credit_balance_exhausted"}}', None),
    ("application/json", b'{"error":{"type":[],"code":{}}}', None),
    ("application/json", b" " * 4097, None),
    ("text/html", b'{"error":{"code":"slow_down"}}', None),
])
def test_openai_429_machine_codes_only(mime, raw, reason):
    from email.message import Message
    from io import BytesIO
    body = BytesIO(raw)
    body.headers = Message()
    body.headers["Content-Type"] = mime
    assert OpenAI.quota_error(body) == reason


def value_frames(value):
    from test_nexus_responses_stream import message_frames
    def replace(item):
        if isinstance(item, str):
            return {"বাংলা ": value, "৩": "", "বাংলা ৩": value}.get(item, item)
        if isinstance(item, dict):
            return {key: replace(child) for key, child in item.items()}
        if isinstance(item, list):
            return [replace(child) for child in item]
        return item
    return replace(message_frames())


@pytest.mark.parametrize(("mode", "expected_calls", "expected_state", "expected_reason"), [
    ("match", 2, "completed", None),
    ("mismatch", 2, "failed", "invalid_tool_confirmation"),
    ("budget", 1, "partial", "paid_request_budget"),
    ("spend", 1, "partial", "provider_budget_exceeded"),
    ("truncated", 2, "interrupted", "incomplete_stream"),
])
def test_bounded_stateless_responses_roundtrip(monkeypatch, wire, service, mode, expected_calls,
                                               expected_state, expected_reason):
    from test_nexus_responses_stream import calculator_frames
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP", "yes")
    p = config(monkeypatch, "gpt-6-luna", "responses")
    if mode == "spend":
        from app.conversation.usage import spend_reservation
        monkeypatch.setenv("SORA_OPENAI_TURN_NANO_USD", str(spend_reservation(p.model, 256)))
    if mode == "budget":
        p.paid_caps = (1, 1)
    server, _, req = service(provider=p)
    cookie = login(req)
    store = server.engine.store
    chat = store.create()["id"]
    route = f"conversations/{chat}/messages"
    draft = {"text": "/verify-calc-roundtrip 1+2", "request_id": str(uuid4()), "approved_context": True,
             "approved_provider": "OpenAI", "approved_model": p.model, "approved_endpoint": "responses"}
    assert req("POST", route, draft, cookie)[0] == 403 and not wire.requests
    d = draft | {"approved_tool_roundtrip": True}
    followup = value_frames("wrong secret-like fixture" if mode == "mismatch" else "3")
    wire.payloads[:] = [response_wire(calculator_frames()),
                        response_wire(followup[:-1] if mode == "truncated" else followup)]
    status, _, body = req("POST", route, d, cookie)
    assert status == 202, body
    mid = json.loads(body)["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    row = store.message(mid)
    assert (row["state"], row["error"]) == (expected_state, expected_reason), row
    assert "Local calculation: 3." in row["text"]
    assert "wrong secret-like fixture" not in row["text"]
    assert ("confirmed the local result" in row["text"]) is (mode == "match")
    assert len(wire.requests) == expected_calls
    if expected_state == "partial":
        for _, worker in tuple(server.engine.active.values()):
            worker.join(3)
        usage = store.task_usage(mid)
        attempt, = usage["attempts"]
        assert attempt["state"] == "partial" and attempt["local_tools"] == 1
        assert usage["completed"] == 1 and usage["estimate_nano_usd"] is None
        assert attempt["prompt_tokens"] is None
        replay = req("GET", f"messages/{mid}/events", cookie=cookie)[2]
        event = json.loads(replay.split(b"data: ")[1])
        assert event == {"state": "partial", "error": expected_reason, "delta": row["text"]}
        assert store.chat(chat)["messages"][-1]["state"] == "partial"
        with store.tx(False) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    if expected_calls == 2:
        first, second = (x[2] for x in wire.requests)
        assert first["store"] is second["store"] is False
        assert "tools" not in second and "previous_response_id" not in second
        assert second["input"][:len(first["input"])] == first["input"]
        call, out = second["input"][-2:]
        assert call["type"] == "function_call" and call["call_id"] == "call_calc"
        assert out == {"type": "function_call_output", "call_id": "call_calc", "output": "3"}
    assert json.loads(req("POST", route, d, cookie)[2])["id"] == mid
    assert len(wire.requests) == expected_calls


@pytest.mark.parametrize(("endpoint", "roundtrip"), [
    ("chat/completions", False), ("responses", False), ("responses", True),
])
def test_owner_session_revoked_at_terminal_prevents_local_tool_and_continuation(
        monkeypatch, wire, service, endpoint, roundtrip):
    from threading import Event
    from app.conversation import nexus_tools
    from test_nexus_responses_stream import calculator_frames
    from test_orbit_ii_native import tool_result

    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP", "yes")
    p = config(monkeypatch, "gpt-6-luna", endpoint)
    server, _, req = service(provider=p)
    cookie = login(req)
    revoked, executed = Event(), []
    original_auth, original_compute = server.auth.valid, nexus_tools.compute
    monkeypatch.setattr(server.auth, "valid", lambda token: not revoked.is_set() and original_auth(token))

    def compute_once(expression):
        executed.append(expression)
        return original_compute(expression)

    monkeypatch.setattr(nexus_tools, "compute", compute_once)
    if endpoint == "responses":
        wire.payload = response_wire(calculator_frames())
        marker = b'"response.completed"'
    else:
        wire.payload = tool_result("1+2")
        marker = b"[DONE]"

    def before_terminal(line):
        if marker in line:
            revoked.set()

    wire.on_readline = before_terminal
    chat = server.engine.store.create()["id"]
    draft = {"text": "/verify-calc" + ("-roundtrip" if roundtrip else "") + " 1+2",
             "request_id": str(uuid4()), "approved_context": True,
             "approved_provider": "OpenAI", "approved_model": p.model}
    if endpoint == "responses":
        draft["approved_endpoint"] = endpoint
    if roundtrip:
        draft["approved_tool_roundtrip"] = True
    status, _, body = req("POST", f"conversations/{chat}/messages", draft, cookie)
    assert status == 202, body
    mid = json.loads(body)["id"]
    for _, worker in tuple(server.engine.active.values()):
        worker.join(4)
    row = server.engine.store.message(mid)
    assert revoked.is_set() and not executed and len(wire.requests) == 1
    assert (row["state"], row["error"]) == ("failed", "tool_approval_revoked")
    assert "Local calculation" not in row["text"]
