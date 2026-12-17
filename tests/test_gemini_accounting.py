import json
from unittest.mock import Mock

import pytest

from app.conversation.providers import Control, ProviderFailure
from scripts import gemini_accounting as accounting
from scripts import live_evaluation as live

QUESTION = [{"role": "user", "content": "What time?"}]


def fixture():
    mock = Mock()
    mock.count.return_value = {"totalTokens": 4096}
    mock.generate.return_value = {"modelVersion": "offline-fixture-001", "usageMetadata": {
        "promptTokenCount": 4096, "candidatesTokenCount": 380, "thoughtsTokenCount": 4, "totalTokenCount": 4480}}
    return mock


@pytest.mark.parametrize("text", ["Review", "বাংলা", '🧭 e\u0301 é "\\\n', "knowledge " * 1300])
def test_same_native_request_exact_limits(text):
    mock = fixture()
    turns = [*QUESTION, {"role": "assistant", "content": "Noon"}, {"role": "user", "content": text}]
    ledger = accounting.Rehearsal()
    ledger.inputs, ledger.outputs = 16384, 1408
    assert ledger.simulate(mock, Control(10), "Rules " * 2500, turns, thinking=4) == 4480
    assert (ledger.inputs, ledger.outputs) == (20480, 1792)
    destination, count = mock.count.call_args.args
    assert destination == accounting.BASE + ":countTokens"
    target, body = mock.generate.call_args.args
    assert target == accounting.BASE + ":generateContent"
    assert count == b'{"generateContentRequest":' + body + b'}'
    request = json.loads(body)
    assert request["systemInstruction"]["parts"][0]["text"] == "Rules " * 2500
    assert request["contents"] == [{"role": r, "parts": [{"text": t}]}
                                   for r, t in zip(["user", "model", "user"], ["What time?", "Noon", text])]
    assert request["generationConfig"] == {"candidateCount": 1, "maxOutputTokens": 384,
                                            "thinkingConfig": {"thinkingBudget": 4}}


@pytest.mark.parametrize("count", [None, {}, [], {"totalTokens": 1, "extra": 2},
                                    *({"totalTokens": n} for n in (True, 1.5, "10", 0, -1, 4097))])
def test_bad_count_blocks(count):
    mock = fixture()
    mock.count.return_value = count
    ledger = accounting.Rehearsal()
    with pytest.raises(ValueError):
        ledger.simulate(mock, Control(10), "Rules", QUESTION)
    assert ledger.stopped and not ledger.used and not mock.generate.called


@pytest.mark.parametrize("case", ["cancel", "down", "requests", "output", "input", "thinking", "over", "duplicate"])
def test_denial(case):
    mock, ledger, control = fixture(), accounting.Rehearsal(), Control(10)
    if case == "duplicate":
        ledger.simulate(mock, control, "Rules", QUESTION, thinking=4)
        mock.reset_mock()
    if case == "cancel":
        mock.count.side_effect = lambda *_: control.stop("cancelled")
    if case == "down":
        mock.count.side_effect = TimeoutError
    if case == "requests":
        ledger.used.update(range(5))
    if case == "output":
        ledger.outputs = 1409
    if case == "input":
        ledger.inputs = 16385
    with pytest.raises((ValueError, TimeoutError, ProviderFailure)):
        ledger.simulate(mock, control, "Rules", QUESTION, 385 if case == "over" else 384,
                        384 if case == "thinking" else 4)
    assert ledger.stopped and not mock.generate.called


@pytest.mark.parametrize("field,value", [("modelVersion", None), ("modelVersion", "gemini-2.5-flash"),
    ("usageMetadata", None), ("promptTokenCount", 4095), ("totalTokenCount", 4481),
    ("thoughtsTokenCount", True), ("thoughtsTokenCount", 5), ("candidatesTokenCount", 381),
    ("cachedContentTokenCount", 1)])
def test_bad_receipt_stops_with_full_reservation(field, value):
    mock, ledger = fixture(), accounting.Rehearsal()
    receipt = mock.generate.return_value
    row = receipt if field in receipt else receipt["usageMetadata"]
    if value is None:
        del row[field]
    else:
        row[field] = value
        if field in {"thoughtsTokenCount", "candidatesTokenCount"}:
            receipt["usageMetadata"]["totalTokenCount"] = 4481
    with pytest.raises(ValueError):
        ledger.simulate(mock, Control(10), "Rules", QUESTION, thinking=4)
    with pytest.raises(ValueError, match="stopped"):
        ledger.simulate(mock, Control(10), "Next", QUESTION)
    assert ledger.outputs == 384 and mock.generate.call_count == 1


@pytest.mark.parametrize("case", ["model", "alias", "empty", "tools", "parts", "duplicate", "numeric", "invalid"])
def test_compatibility_gate_before_counter(case):
    payload = {"model": live.GEMINI_MODEL, "stream": True, "stream_options": {"include_usage": True},
               "max_tokens": 384, "messages": QUESTION}
    if case == "model":
        del payload["model"]
    if case == "alias":
        payload["model"] = "gemini-3.5-flash-lite"
    if case == "tools":
        payload["tools"] = []
    if case in {"empty", "parts"}:
        payload["messages"] = [dict(role="user", content=" " if case == "empty" else [])]
    if case == "numeric":
        payload["stream_options"]["include_usage"] = 1
    body = accounting.serialize(payload)
    if case == "duplicate":
        body = b'{"stream":false,' + body[1:]
    if case == "invalid":
        body = b'\xff'
    counter = Mock(return_value=10)
    with pytest.raises(ProviderFailure, match="evaluation_payload_not_approved"):
        live.EvaluationBudget(counter).admit(live.GEMINI_BASE, body, Control(10))
    counter.assert_not_called()
