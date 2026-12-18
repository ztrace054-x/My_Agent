"""Real SORA owner admission and wire contracts; the provider HTTP is synthetic."""
import json
from uuid import uuid4

import pytest

from app.conversation import providers
from app.conversation.providers import Control, ProviderFailure
from test_openai_provider import sse, wire  # noqa: F401
from test_orbit_provider import settings
from test_owner_auth import service  # noqa: F401
from test_public_intelligence import login

USAGE = {"prompt_tokens": 61, "completion_tokens": 9, "total_tokens": 70}
DONE = b"data: [DONE]\n\n"


def frame(delta, finish=None, *, index=0):
    return sse(choices=[{"index": index, "delta": delta, "finish_reason": finish}])


def call(args, *, name="calculate", call_id="call_fixture_1", index=0, call_type="function"):
    return frame({"tool_calls": [{"index": index, "type": call_type, "id": call_id,
                                 "function": {"name": name, "arguments": args}}]})


def tool_result(expr):
    args = json.dumps({"expression": expr})
    k = len(args) // 2
    return (frame({"role": "assistant", "content": None}) + call(args[:k]) +
            frame({"tool_calls": [{"index": 0, "function": {"arguments": args[k:]}}]}) +
            frame({}, "tool_calls") + sse(choices=[], usage=USAGE) + DONE)


@pytest.fixture
def native(monkeypatch, wire):
    settings(monkeypatch, "OpenAI")
    monkeypatch.setenv("SORA_OPENAI_MODEL", "gpt-6-luna")
    monkeypatch.delenv("SORA_OPENAI_FREE_CONFIRMED", raising=False)
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_TOOL", "yes")
    return providers.configured_provider()


def test_owner_native_protocol_exact_arg_privacy_accounting_and_retry_id(native, wire, service):
    server, _, req = service(provider=native, options=(native,))
    cookie = login(req)
    store = server.engine.store
    chat = store.create()["id"]
    mid, _ = store.reserve(chat, str(uuid4()), "PRIVATE-HISTORY-ORBIT-II", "OpenAI", native.model)
    store.finish(mid, "completed", text="PRIVATE-REPLY-ORBIT-II")
    server.engine.memory.save("personal", "", "fixture", "PRIVATE-MEMORY-ORBIT-II 12 + 8",
                              confirmed=True, share=True)
    server.engine.knowledge.ingest_upload("fixture.md", b"PRIVATE-KNOWLEDGE-ORBIT-II 12 + 8",
                                         approve=True, share=True)
    route = f"conversations/{chat}/messages"
    draft = {"text": "/verify-calc ১২ + ৮", "request_id": str(uuid4())}
    wire.payload = tool_result("12 + 8")
    assert req("POST", route, draft, cookie)[0] == 403
    assert req("POST", route, draft | {"local_only": True}, cookie)[0] == 409
    approved = {"approved_context": True, "approved_provider": "OpenAI", "approved_model": native.model}
    assert req("POST", route, draft | approved | {"approved_model": "wrong"}, cookie)[0] == 409
    assert not wire.requests
    status, _, response = req("POST", route, draft | approved, cookie)
    assert status == 202
    mid = json.loads(response)["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    assert store.message(mid)["text"] == "OpenAI tool request verified. Local calculation: 20."
    assert json.loads(req("POST", route, draft | approved, cookie)[2])["id"] == mid
    assert len(wire.requests) == 1
    _, path, payload, _ = wire.requests[0]
    serialized = json.dumps(payload, separators=(",", ":"))
    assert len(serialized) < 575 and serialized.count("12 + 8") == 1 and "PRIVATE-" not in serialized
    assert path == "/v1/chat/completions" and payload["parallel_tool_calls"] is False
    assert payload["max_completion_tokens"] == 256 and payload["store"] is False
    assert payload["reasoning_effort"] == "none"
    assert payload["tools"][0]["function"]["parameters"]["additionalProperties"] is False
    assert payload["tools"][0]["function"]["strict"] is True
    status = json.loads(req("GET", "provider", cookie=cookie)[2])
    assert status["paid_budget"] == {"daily_remaining": 1, "monthly_remaining": 2}
    # Wait for the already-admitted worker to finish its post-terminal usage write.
    for worker in tuple(server.engine.active.values()):
        worker[1].join(1)
    with store.tx(False) as db:
        assert tuple(db.execute("SELECT prompt_tokens,completion_tokens,total_tokens FROM model_usage").fetchone()) == (61, 9, 70)


@pytest.mark.parametrize(("payload", "error"), [
    (call('{"expression":"0+0"}') + frame({}, "tool_calls") + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2"}', name="retrieve") + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2"}', call_id="https://fixture.invalid/") + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2"}', index=1) + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2"}', call_type="custom") + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2","x":1}') + frame({}, "tool_calls") + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2","expression":"2+2"}') + frame({}, "tool_calls") + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2"') + frame({}, "tool_calls") + DONE, "invalid_tool_call"),
    (call("9" * 481) + DONE, "invalid_tool_call"),
    (call('{"expression":"2+2"}') * 2 + DONE, "invalid_tool_call"),
    (frame({"content": "Fabricated answer."}, "stop") + DONE, "invalid_tool_call"),
    (frame({"refusal": "private provider prose"}, "stop") + DONE, "provider_declined"),
    (frame({}, "content_filter") + DONE, "provider_declined"),
    (frame({}, "length") + DONE, "incomplete_response"),
    (call('{"expression":"2+2"}') + frame({}, "tool_calls"), "incomplete_stream"),
    (call('{"expression":"2+2"}') + DONE, "incomplete_stream"),
])
def test_invalid_native_stream_never_reports_arithmetic_or_retries(native, wire, payload, error):
    c = Control(2)
    c.native_calculation = "2+2"
    c.reserve_paid = lambda *args: True
    wire.payload = payload
    calculator = native.stream([{"role": "user", "text": "calculate"}], c)
    with pytest.raises(ProviderFailure, match=f"^{error}$"):
        next(calculator)
    assert len(wire.requests) == 1 and len(c.attempts) == 1 and not c.attempts[0].success
    assert wire.response.closed


@pytest.mark.parametrize(("setting", "value", "question", "error"), [
    ("SORA_OPENAI_CALCULATOR_TOOL", "no", "/verify-calc 8-2", "openai_calculator_not_available"),
    ("SORA_OPENAI_CHAT_SCHEMA", "legacy-system", "/verify-calc 8-2", "openai_calculator_not_available"),
    ("SORA_OPENAI_CALCULATOR_TOOL", "yes", "/verify-calc 8/0", "invalid_calculator_expression"),
    ("SORA_OPENAI_CALCULATOR_TOOL", "yes", "/verify-calc 8**2", "invalid_calculator_expression"),
    ("SORA_OPENAI_CALCULATOR_TOOL", "yes", "/verify-calc 12 then do other work", "invalid_calculator_expression"),
])
def test_unsupported_or_invalid_request_reserves_no_usage(monkeypatch, wire, service, setting, value, question, error):
    settings(monkeypatch, "OpenAI")
    monkeypatch.setenv("SORA_OPENAI_MODEL", "gpt-6-luna")
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_TOOL", "yes")
    monkeypatch.setenv(setting, value)
    provider = providers.configured_provider()
    server, _, req = service(provider=provider)
    cookie = login(req)
    chat = server.engine.store.create()["id"]
    status, _, result = req("POST", f"conversations/{chat}/messages", {"text": question, "request_id": str(uuid4()),
           "approved_context": True, "approved_provider": "OpenAI", "approved_model": provider.model}, cookie)
    assert status in (400, 409) and json.loads(result)["error"] == error
    assert len(wire.requests) == 0
    assert server.engine.store.paid_budget_status("OpenAI", provider.paid_caps)["daily_remaining"] == 2


def test_configured_profile_can_disable_tool_without_disabling_chat(native, wire, service, monkeypatch):
    profile = {"provider": "OpenAI", "model": native.model, "capabilities": ["chat"],
               "context_bytes": 65536, "turn_bytes": 65536, "output_tokens": 512, "calls": 1, "priority": 1}
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([profile]))
    server, _, req = service(provider=native)
    cookie = login(req)
    assert "openai_calculator_tool" not in json.loads(req("GET", "provider", cookie=cookie)[2])
    chat = server.engine.store.create()["id"]
    result = req("POST", f"conversations/{chat}/messages",
                 {"text": "/verify-calc 8 - 2", "request_id": str(uuid4()), "approved_context": True,
                  "approved_provider": "OpenAI", "approved_model": native.model}, cookie)
    assert result[0] == 409 and not wire.requests


def test_rejected_native_tool_never_retries_and_local_operation_still_succeeds(native, wire, service):
    server, _, req = service(provider=native)
    cookie = login(req)
    chat = server.engine.store.create()["id"]
    route = f"conversations/{chat}/messages"
    wire.payload = call('{"expression":"999+1"}') + frame({}, "tool_calls") + DONE
    status, _, data = req("POST", route, {"text": "/verify-calc 2 + 3", "request_id": str(uuid4()),
           "approved_context": True, "approved_provider": "OpenAI", "approved_model": native.model}, cookie)
    assert status == 202
    mid = json.loads(data)["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    failed = server.engine.store.message(mid)
    assert failed["state"] == "failed" and failed["error"] == "invalid_tool_call"
    assert "999" not in failed["text"] and "No automatic retry" in failed["text"]
    status, _, data = req("POST", route, {"text": "/calc 2 + 3", "request_id": str(uuid4()),
                                          "local_only": True}, cookie)
    assert status == 202
    later = json.loads(data)["id"]
    req("GET", f"messages/{later}/events", cookie=cookie)
    assert server.engine.store.message(later)["text"] == "Local calculation: 5."
    assert len(wire.requests) == 1


def test_cancellation_after_break_never_produces_a_success_record(native, wire):
    c = Control(2)
    c.native_calculation = "9+2"
    c.reserve_paid = lambda *args: True
    wire.payload = tool_result("9+2")
    stream = native.stream([{"role": "user", "text": "Calculate."}], c)
    assert next(stream).endswith("11.")
    assert c.stop("cancelled")
    with pytest.raises(ProviderFailure, match="cancelled"):
        next(stream)
    assert len(wire.requests) == 1 and not c.attempts[0].success
