import json
import pytest

from app.conversation.nexus_tools import ToolRun, ToolRejected, calculator_scope
from app.conversation.providers import Control, ProviderFailure
from app.conversation.usage import estimate_nano_usd, spend_reservation
from test_nexus_openai_admission import config, response_wire, value_frames, prompt
from test_nexus_responses_stream import calculator_frames, message_frames, event, response
from test_openai_provider import wire
from test_orbit_ii_native import tool_result, frame, DONE
from types import SimpleNamespace
from uuid import uuid4
from test_owner_auth import service
from test_public_intelligence import login


def test_exact_byte_limit():
    run = ToolRun(calculator_scope("1"), authorized=lambda: True, cancelled=lambda: False)
    args = '{"expression":"১"}'
    raw = args.ljust(1025 - (len(args.encode()) - len(args)))
    assert len(raw.encode()) == 1025
    with pytest.raises(ToolRejected, match="invalid_tool_arguments"):
        run.execute("calculate", "call", raw, terminal=True)
    assert not run._attempted


def test_subsets():
    tokens = dict(prompt_tokens=100, cached_input_tokens=20, completion_tokens=50, thinking_tokens=10)
    assert estimate_nano_usd("gpt-6-luna", tokens) == 33200
    assert estimate_nano_usd("gpt-6-luna", {}) is None
    assert estimate_nano_usd("gpt-6-luna", tokens | {"thinking_tokens": 51}) is None


def control():
    c = Control(10)
    c.reserve_paid = lambda *_: True
    c.prompt = SimpleNamespace(messages=prompt())
    c.max_output_tokens = 256
    return c


@pytest.mark.parametrize("model", ["gpt-6.1-terra", "unknown-future-model"])
def test_no_native_transport(monkeypatch, wire, model):
    p = config(monkeypatch, model)
    c = control()
    c.native_calculation = "1+2"
    with pytest.raises(ProviderFailure, match="provider_unsupported_capability"):
        list(p.stream([], c))
    assert not wire.connections


@pytest.mark.parametrize("mode", ["chat", "terra", "bound", "unknown"])
def test_roundtrip(monkeypatch, wire, mode):
    monkeypatch.setenv("SORA_OPENAI_CHAT_ROUNDTRIP", "yes")
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP", "yes")
    chat = mode == "chat"
    model = "gpt-6-luna" if chat else "gpt-6.1-terra"
    p = config(monkeypatch, model, "chat/completions" if chat else "responses")
    c = control()
    c.native_calculation = "1+2"
    c.native_roundtrip = True
    frames = calculator_frames()
    reasoning = {"type": "reasoning", "id": "rs_one", "summary": [], "encrypted_content": "opaque"}
    for f in frames[1:-1]:
        f["output_index"] = 1
    frames[-1]["response"]["output"].insert(0, reasoning)
    frames[1:1] = [event("output_item."+kind, output_index=0, item=reasoning) for kind in ("added", "done")]
    wire.payloads[:] = ([tool_result("1+2"), frame({"content": "3"}, "stop")+DONE] if chat else
                        [response_wire(frames), response_wire(value_frames("3"))])
    if mode in {"bound", "unknown"}:
        monkeypatch.setenv("SORA_OPENAI_TURN_NANO_USD",
                           "bad" if mode == "unknown" else str(spend_reservation(model, 256)))
    if mode == "unknown":
        with pytest.raises(ProviderFailure, match="provider_budget_exceeded"):
            list(p.stream([], c))
        assert not wire.connections
        return
    assert "Local calculation: 3." in "".join(p.stream([], c))
    if mode == "bound":
        assert c.attempts[0].reported_tokens() == {}
        with pytest.raises(ProviderFailure, match="provider_budget_exceeded"):
            list(p.stream([], c))
        assert len(wire.requests) == 1
        return
    assert list(p.stream([], c)) == ["3"]
    first, second = [req[2] for req in wire.requests]
    assert not second["store"] and "tools" not in second and first["parallel_tool_calls"] is False
    if chat:
        call, result = second["messages"][-2:]
        assert call["tool_calls"][0]["id"] == result["tool_call_id"] and result["content"] == "3"
        assert first["reasoning_effort"] == "none"
    else:
        assert second["input"][-3] == reasoning and second["input"][-1]["call_id"] == "call_calc"


def test_partial(monkeypatch, wire):
    p = config(monkeypatch, "gpt-6.1-terra", "responses")
    c = control()
    wire.payload = response_wire(message_frames()[:5] + [
        event("incomplete", response=response([], "incomplete", incomplete_details={"reason": "max_output_tokens"}))])
    with pytest.raises(ProviderFailure, match="incomplete_response"):
        list(p.stream([], c))
    assert c.partial_response == {"state": "partial", "text": "বাংলা ৩"} and not c.attempts[0].success


@pytest.mark.parametrize("endpoint", ["responses", "chat/completions"])
@pytest.mark.parametrize("continuation", [False, True])
def test_mean(monkeypatch, wire, service, endpoint, continuation):
    monkeypatch.setenv("SORA_OPENAI_MEAN_ROUNDTRIP", "yes")
    monkeypatch.setenv("SORA_OPENAI_CHAT_ROUNDTRIP", "yes")
    monkeypatch.setenv("SORA_OPENAI_MEAN_TOOL", "yes")
    p = config(monkeypatch, "gpt-6-luna", endpoint)
    server, _, req = service(provider=p)
    cookie = login(req)
    store = server.engine.store
    chat = store.create()["id"]
    route = f"conversations/{chat}/messages"
    data = dict(text="/verify-mean ২,৪,৬", request_id=str(uuid4()), approved_context=True,
                approved_provider="OpenAI", approved_model=p.model)
    if endpoint == "responses":
        data["approved_endpoint"] = endpoint
    if continuation:
        data["text"] = "/verify-mean-roundtrip ২,৪,৬"
        data["approved_tool_roundtrip"] = True
    assert req("POST", route, data, cookie)[0] == 403 and not wire.requests
    args = '{"values":"২,৪,৬"}'
    if endpoint == "responses":
        frames = calculator_frames()
        frames[2]["delta"], frames[3]["delta"] = args[:12], args[12:]
        wire.payload = response_wire(frames).replace(b"calculate", b"mean").replace(
            b'expression', b'values').replace(b'1+2', '২,৪,৬'.encode())
    else:
        from test_orbit_ii_native import call
        wire.payload = (call(args[:12], name="mean") + frame({"tool_calls": [
            {"index": 0, "function": {"arguments": args[12:]}}]}) + frame({}, "tool_calls") + DONE)
    if continuation:
        followup = response_wire(value_frames("4")) if endpoint == "responses" else frame({"content": "4"}, "stop")+DONE
        wire.payloads[:] = [wire.payload, followup]
    status, _, body = req("POST", route, data | {"approved_mean": True}, cookie)
    assert status == 202, body
    mid = json.loads(body)["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    row = store.message(mid)
    assert row["state"] == "completed" and "Local mean: 4." in row["text"], row
    assert len(wire.requests) == 1 + int(continuation)


def test_cancellation_before_execution(monkeypatch, wire):
    p = config(monkeypatch, "gpt-6-luna")
    c = control()
    c.native_calculation = "1+2"
    wire.payload = tool_result("1+2")
    calls = []
    monkeypatch.setattr("app.conversation.nexus_tools.compute", calls.append)
    def stop(line):
        if b"[DONE]" in line:
            c.stop("cancelled")
    wire.on_readline = stop
    with pytest.raises(ProviderFailure, match="cancelled"):
        list(p.stream([], c))
    assert not calls and not c.attempts[0].success and len(wire.requests) == 1


def test_context_exact_records():
    from app.conversation import reasoning
    a = {"body": "limit = 512" * 20, "citation": "K1"}
    b = dict(a, citation="K2")
    packet = reasoning.unique_records(json.dumps([a, b, a]))
    assert json.loads(packet) == [a, b]
    with pytest.raises(ValueError, match="budget"):
        reasoning.assemble([{"role": "user", "text": "Explain this."}], reasoning.classify("Explain this."),
                           budget=10000, estimated_token_budget=10)


@pytest.mark.parametrize("change", ["model", "endpoint", "cap", "argument", "cost", "session", "context"])
def test_continuation_binding(monkeypatch, wire, change):
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP", "yes")
    p = config(monkeypatch, "gpt-6-luna", "responses")
    c = control()
    c.native_calculation = "1+2"
    c.native_roundtrip = True
    wire.payload = response_wire(calculator_frames())
    assert "Local calculation: 3." in "".join(p.stream([], c))
    if change == "model":
        p = config(monkeypatch, "gpt-6.1-terra", "responses")
    elif change == "endpoint":
        p = config(monkeypatch, "gpt-6-luna")
    elif change == "cap":
        c.max_output_tokens = 512
    elif change == "argument":
        c.native_calculation = "3+4"
    elif change == "context":
        c.prompt.messages[0]["content"] = "unauthorized change"
    elif change == "session":
        c.tool_session_allowed = lambda: True
    else:
        monkeypatch.setenv("SORA_OPENAI_TURN_NANO_USD", "5000000000")
    with pytest.raises(ProviderFailure, match="tool_approval_revoked"):
        list(p.stream([], c))
    assert len(wire.requests) == 1
