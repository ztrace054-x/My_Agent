"""Synthetic wire regressions; no provider requests or credentials."""

import copy
import json

import pytest

from app.conversation.nexus_responses import MAX_PACKET, MAX_TEXT, ResponsesStream
from app.conversation.providers import ProviderFailure


def event(kind, **values):
    return {"type": f"response.{kind}", **values}


def response(output, status="completed", **values):
    return {"id": "resp_one", "status": status, "output": output, **values}


def feed(decoder, frames):
    return [decoder(json.dumps(dict(frame, sequence_number=i)).encode()) for i, frame in enumerate(frames)]


def creation():
    return event("created", response=response([], "in_progress"))


def message_frames():
    id_fields = {"output_index": 0, "item_id": "msg_a", "content_index": 0}
    msg = {"id": "msg_a", "type": "message", "role": "assistant"}
    value = "বাংলা ৩"
    part = {"type": "output_text", "text": value, "annotations": []}
    final = dict(msg, status="completed", content=[part])
    return [
        creation(),
        event("output_item.added", output_index=0, item=dict(msg, status="in_progress", content=[])),
        event("content_part.added", part=dict(part, text=""), **id_fields),
        event("output_text.delta", delta="বাংলা ", **id_fields),
        event("output_text.delta", delta="৩", **id_fields),
        event("output_text.done", text=value, **id_fields),
        event("content_part.done", part=copy.deepcopy(part), **id_fields),
        event("output_item.done", output_index=0, item=copy.deepcopy(final)),
        event("completed", response=response([final], usage={
            "input_tokens": 40, "input_tokens_details": {"cached_tokens": 12},
            "output_tokens": 21, "output_tokens_details": {"reasoning_tokens": 8}, "total_tokens": 61,
        })),
    ]


def calculator_frames():
    task = {"type": "function_call", "id": "fc_calculation", "call_id": "call_calc", "name": "calculate"}
    args = '{"expression":"1+2"}'
    final = dict(task, arguments=args)
    return [
        creation(),
        event("output_item.added", output_index=0, item=dict(task, arguments="")),
        event("function_call_arguments.delta", item_id=task["id"], output_index=0, delta=args[:9]),
        event("function_call_arguments.delta", item_id=task["id"], output_index=0, delta=args[9:]),
        event("function_call_arguments.done", item_id=task["id"], output_index=0, arguments=args),
        event("output_item.done", output_index=0, item=copy.deepcopy(final)),
        event("completed", response=response([final])),
    ]


def test_text_packet_released_once_only_after_terminal():
    stream = ResponsesStream(ProviderFailure)
    frames = message_frames()
    packets = feed(stream, frames)
    assert packets[:-1] == [None] * (len(frames) - 1)
    assert stream.completed
    assert stream.verified_output is None
    assert packets[-1] == {
        "choices": [{"index": 0, "delta": {"content": "বাংলা ৩"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 21, "total_tokens": 61,
                  "prompt_tokens_details": {"cached_tokens": 12},
                  "completion_tokens_details": {"reasoning_tokens": 8}},
    }
    with pytest.raises(ProviderFailure, match="^invalid_stream$"):
        feed(stream, [frames[-1]])


def test_calculator_needs_final_correlated_response():
    frames = calculator_frames()
    stream = ResponsesStream(ProviderFailure, "1+2")
    assert feed(stream, frames[:-1]) == [None] * (len(frames)-1)
    assert not stream.completed
    with pytest.raises(ProviderFailure, match="^incomplete_stream$"):
        stream.verified_output()
    terminal = dict(frames[-1], sequence_number=len(frames))
    packet = stream(json.dumps(terminal).encode())
    assert stream.completed
    assert packet == {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": None}
    assert stream.verified_output().endswith("3.")


@pytest.mark.parametrize(("position", "key", "value", "reason"), [
    (1, "output_index", True, "invalid_stream"),
    (1, "output_index", 2, "invalid_stream"),
    (2, "item_id", "fc_wrong", "invalid_stream"),
    (2, "response_id", "resp_other", "invalid_stream"),
    (2, "delta", "x"*1000, "invalid_tool_call"),
    (3, "delta", "", "invalid_tool_call"),
    (4, "arguments", '{"expression":"9+9"}', "invalid_tool_call"),
    (4, "arguments", "", "invalid_tool_call"),
    (5, "item", {"type": "function_call", "id": "fc_calculation", "call_id": "other"}, "invalid_tool_call"),
    (6, "response", response([], "incomplete"), "incomplete_response"),
    (6, "response", response([], "completed"), "invalid_stream"),
    (6, "response", {"id": "resp_other", "status": "completed", "output": []}, "invalid_stream"),
])
def test_calculator_rejects_bad_correlations(position, key, value, reason):
    frames = calculator_frames()
    frames[position][key] = value
    stream = ResponsesStream(ProviderFailure, "1+2")
    with pytest.raises(ProviderFailure, match=f"^{reason}$"):
        feed(stream, frames)
    assert not stream.completed


@pytest.mark.parametrize("arguments", [
    '{"expression":"1+2","expression":"1+2"}',
    '{"expression":"9+9"}',
    '{"expression":"1+2","extra":true}',
    '{"expression":1}',
    '{"expression":"1+2"} trailing',
    '{"expression": NaN}',
    '[]',
])
def test_calculator_requires_exact_closed_json(arguments):
    frames = calculator_frames()
    frames[2]["delta"], frames[3]["delta"] = arguments[:9], arguments[9:]
    frames[4]["arguments"] = arguments
    stream = ResponsesStream(ProviderFailure, "1+2")
    with pytest.raises(ProviderFailure, match="^invalid_tool_call$"):
        feed(stream, frames)
    assert not stream.completed


@pytest.mark.parametrize(("terminal", "payload", "reason"), [
    ("failed", response([], "failed", error={"message": "untrusted"}), "provider_error"),
    ("incomplete", response([], "incomplete", incomplete_details={"reason": "max_output_tokens"}), "incomplete_response"),
    ("incomplete", response([], "incomplete", incomplete_details={"reason": "content_filter"}), "provider_declined"),
    ("refusal.delta", None, "provider_declined"),
])
def test_partial_text_never_released_as_complete(terminal, payload, reason):
    stream = ResponsesStream(ProviderFailure)
    frames = message_frames()[:4]
    assert feed(stream, frames) == [None] * len(frames)
    attempted = dict(event(terminal, response=payload), sequence_number=len(frames))
    with pytest.raises(ProviderFailure, match=f"^{reason}$"):
        stream(json.dumps(attempted).encode())
    assert not stream.completed


@pytest.mark.parametrize(("frame", "mutation"), [
    (3, {"delta": "\ud800"}),
    (3, {"delta": "x"*(MAX_TEXT+1)}),
    (5, {"text": "replacement"}),
    (6, {"part": {"type": "output_text", "text": "বাংলা ৩", "annotations": [{"type": "url_citation"}]}}),
    (7, {"item": {"type": "message", "id": "msg_a", "content": []}}),
    (8, {"response": response([], error={"message": "contradiction"})}),
])
def test_only_correlated_bounded_text_emitted(frame, mutation):
    frames = message_frames()
    frames[frame].update(mutation)
    stream = ResponsesStream(ProviderFailure)
    with pytest.raises(ProviderFailure, match="^invalid_stream$"):
        feed(stream, frames)
    assert not stream.completed


@pytest.mark.parametrize("packet", [
    b"[DONE]", b"\xff", b"[]", b'{"type":"a","type":"b"}', b'{"value":NaN}', b" "*(MAX_PACKET+1),
])
def test_invalid_packets_cannot_claim_success(packet):
    stream = ResponsesStream(ProviderFailure)
    with pytest.raises(ProviderFailure, match="^invalid_stream$"):
        stream(packet)
    assert not stream.completed


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": True, "output_tokens": 2, "total_tokens": 3},
                                   {"input_tokens": 40, "output_tokens": 20, "total_tokens": 61}])
def test_missing_or_inconsistent_total_is_unknown(usage):
    frames = message_frames()
    frames[-1]["response"]["usage"] = usage
    assert feed(ResponsesStream(ProviderFailure), frames)[-1]["usage"] is None


def test_reasoning_item_no_visible_text_or_tool_execution():
    frames = message_frames()
    reasoning = {"type": "reasoning", "id": "rs_synthetic", "summary": [{"text": "not visible"}],
                 "encrypted_content": "synthetic-opaque"}
    frames[1:1] = [event("output_item.added", output_index=0, item=dict(reasoning, summary=[])),
                    event("output_item.done", output_index=0, item=reasoning)]
    for frame in frames[3:-1]:
        frame["output_index"] = 1
    frames[-1]["response"]["output"].insert(0, reasoning)
    assert feed(ResponsesStream(ProviderFailure), frames)[-1]["choices"][0]["delta"] == {"content": "বাংলা ৩"}


def test_tool_disallowed_for_ordinary_text():
    with pytest.raises(ProviderFailure, match="^invalid_tool_call$"):
        feed(ResponsesStream(ProviderFailure), calculator_frames())
