"""Bounded, offline-testable decoder for the opt-in Responses wire subset."""

import json
import re

from app.core.config import reject_constant, unique_object
from .nexus_tools import calculator_scope
from .calculator import MAX_EXPRESSION, compute

MAX_PACKET = 65_536  # shared SSE line/event bound
MAX_TEXT = 24_576
MAX_ARGUMENTS = 4 * MAX_EXPRESSION
MAX_ITEMS = 8
MAX_EVENTS = 4096
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_REASONS = {"content_filter": "provider_declined", "max_output_tokens": "incomplete_response"}


def _identifier(value):
    return isinstance(value, str) and bool(_IDENTIFIER.fullmatch(value))


def _integer(value, bound=2**61):
    return type(value) is int and 0 <= value < bound


def _json(wire):
    return json.loads(wire, object_pairs_hook=unique_object, parse_constant=reject_constant)


def _bytes(value):
    # Reject lone UTF-16 surrogates accepted by JSON but not representable on the wire.
    return len(value.encode("utf-8", "strict"))


def _usage(raw):
    """Translate endpoint totals; omit malformed fields rather than estimate or zero-fill."""
    if not isinstance(raw, dict):
        return None
    incoming, outgoing, total = (raw.get(k) for k in ("input_tokens", "output_tokens", "total_tokens"))
    if not all(_integer(x) for x in (incoming, outgoing, total)) or incoming + outgoing != total:
        return None
    result = {"prompt_tokens": incoming, "completion_tokens": outgoing, "total_tokens": total}
    for original, target, key, upper in (
        ("input_tokens_details", "prompt_tokens_details", "cached_tokens", incoming),
        ("input_tokens_details", "prompt_tokens_details", "cache_write_tokens", incoming),
        ("output_tokens_details", "completion_tokens_details", "reasoning_tokens", outgoing),
    ):
        details = raw.get(original)
        if isinstance(details, dict):
            value = details.get(key)
            if _integer(value) and value <= upper:
                result.setdefault(target, {})[key] = value
    return result


class ResponsesStream:
    """Only terminally verified content or the exact approved calculator request is released.

    Single request; no transport, continuation dispatch, credentials or arbitrary execution.
    """

    def __init__(self, failure, expression=None, *, execute_calculator=None, scope=None):
        self.failure = failure
        self.expression = expression
        self.scope = scope or (calculator_scope(expression) if expression is not None else None)
        self.execute_calculator = execute_calculator
        self.verified_output = self._calculator_output if self.scope is not None else None
        self.completed = False
        self.terminal_usage = None
        self.response_id = None
        self.items = []
        self.item_ids = set()
        self.sequence = None
        self.events = 0
        self.text_bytes = 0
        self.call_id = None
        self._continuation = ()
        self.partial = None

    def _invalid(self):
        raise self.failure("invalid_stream")

    def _calculator_output(self):
        if not self.completed or self.call_id is None:
            raise self.failure("incomplete_stream")
        if self.execute_calculator is not None:
            item = next(entry for entry in self.items if entry["type"] == "function_call")
            return self.execute_calculator(self.call_id, item["arguments"])
        return f"OpenAI tool request verified. Local calculation: {compute(self.expression)}."

    def continuation_items(self, result):
        # Preserve the original reasoning/function items exactly. The caller
        # must independently approve this second request; no server-side state.
        if not self.completed or self.call_id is None or not self._continuation:
            raise self.failure("incomplete_stream")
        return (*self._continuation, {"type": "function_call_output",
                                     "call_id": self.call_id, "output": result})

    def _add_item(self, event):
        item = event.get("item")
        index = event.get("output_index")
        if (not _integer(index, MAX_ITEMS) or index != len(self.items) or not isinstance(item, dict)
                or not _identifier(item.get("id")) or item["id"] in self.item_ids):
            self._invalid()
        kind = item.get("type")
        record = {"id": item["id"], "type": kind, "done": False}
        if kind == "function_call":
            if (self.scope is None or self.call_id is not None or item.get("name") != self.scope.definition.name
                    or not _identifier(item.get("call_id")) or item.get("arguments") != ""):
                raise self.failure("invalid_tool_call")
            self.call_id = item["call_id"]
            record.update(arguments="", arguments_done=False)
        elif kind == "message":
            if item.get("role") != "assistant" or item.get("content") != []:
                self._invalid()
            record.update(parts={})
        elif kind != "reasoning":
            self._invalid()
        self.item_ids.add(item["id"])
        self.items.append(record)

    def _item(self, event, kind=None):
        index = event.get("output_index")
        if not _integer(index, len(self.items)):
            self._invalid()
        record = self.items[index]
        if (event.get("item_id") != record["id"] or record["done"]
                or (kind is not None and record["type"] != kind)):
            self._invalid()
        return record

    def _argument(self, event, complete):
        record = self._item(event, "function_call")
        fragment = event.get("arguments" if complete else "delta")
        if record["arguments_done"] or not isinstance(fragment, str) or _bytes(fragment) > MAX_ARGUMENTS:
            raise self.failure("invalid_tool_call")
        if complete:
            if fragment != record["arguments"]:
                raise self.failure("invalid_tool_call")
            try:
                arguments = _json(fragment)
            except (ValueError, RecursionError):
                raise self.failure("invalid_tool_call") from None
            if arguments != dict(self.scope._arguments):
                raise self.failure("invalid_tool_call")
            record["arguments_done"] = True
        else:
            if _bytes(record["arguments"]) + _bytes(fragment) > MAX_ARGUMENTS:
                raise self.failure("invalid_tool_call")
            record["arguments"] += fragment

    def _part(self, event, typ):
        record = self._item(event, "message")
        index = event.get("content_index")
        if not _integer(index, MAX_ITEMS):
            self._invalid()
        parts = record["parts"]
        if typ == "response.content_part.added":
            part = event.get("part")
            if isinstance(part, dict) and part.get("type") == "refusal":
                raise self.failure("provider_declined")
            if (index != len(parts) or not isinstance(part, dict) or part.get("type") != "output_text"
                    or part.get("text") != "" or part.get("annotations", [])):
                self._invalid()
            parts[index] = {"text": "", "text_done": False, "part_done": False}
            return
        if index not in parts or parts[index]["part_done"]:
            self._invalid()
        part = parts[index]
        if typ == "response.output_text.delta":
            delta = event.get("delta")
            if part["text_done"] or not isinstance(delta, str):
                self._invalid()
            self.text_bytes += _bytes(delta)
            if self.text_bytes > MAX_TEXT:
                self._invalid()
            part["text"] += delta
        elif typ == "response.output_text.done":
            if part["text_done"] or event.get("text") != part["text"]:
                self._invalid()
            part["text_done"] = True
        else:
            if not part["text_done"] or not self._same_text(event.get("part"), part):
                self._invalid()
            part["part_done"] = True

    @staticmethod
    def _same_text(wire, part):
        return (isinstance(wire, dict) and wire.get("type") == "output_text"
                and wire.get("text") == part["text"] and wire.get("annotations", []) == [])

    def _compare_item(self, item, record):
        if not isinstance(item, dict) or (item.get("id"), item.get("type")) != (record["id"], record["type"]):
            self._invalid()
        kind = record["type"]
        if kind == "function_call":
            if (not record["arguments_done"] or item.get("name") != self.scope.definition.name
                    or item.get("call_id") != self.call_id or item.get("arguments") != record["arguments"]
                    or item.get("status", "completed") != "completed"):
                raise self.failure("invalid_tool_call")
        elif kind == "message":
            parts = record["parts"]
            wire = item.get("content")
            if (item.get("role") != "assistant" or item.get("status") != "completed"
                    or not isinstance(wire, list) or len(wire) != len(parts)
                    or any(not parts[i]["part_done"] or not self._same_text(x, parts[i])
                           for i, x in enumerate(wire))):
                if isinstance(wire, list) and any(isinstance(x, dict) and x.get("type") == "refusal" for x in wire):
                    raise self.failure("provider_declined")
                self._invalid()
        elif record.get("done") and item != record.get("item"):
            self._invalid()

    def _complete(self, response):
        if response.get("status") != "completed":
            raise self.failure("incomplete_response")
        if response.get("error") is not None or response.get("incomplete_details") is not None:
            self._invalid()
        output = response.get("output")
        if not isinstance(output, list) or len(output) != len(self.items):
            self._invalid()
        for item, record in zip(output, self.items):
            if not record["done"]:
                self._invalid()
            self._compare_item(item, record)
        text = "".join(part["text"] for record in self.items if record["type"] == "message"
                       for part in record["parts"].values())
        if self.scope is not None and (
                self.call_id is None or any(record["type"] == "message" for record in self.items)):
            raise self.failure("invalid_tool_call")
        if self.scope is not None:
            self._continuation = tuple(output)
        if self.scope is None and not text:
            raise self.failure("empty_response")
        self.completed = True
        return {"choices": [{"index": 0, "delta": {"content": text} if text else {}, "finish_reason": "stop"}],
                "usage": self.terminal_usage}

    def __call__(self, data):
        if self.completed or not isinstance(data, bytes) or len(data) > MAX_PACKET or self.events >= MAX_EVENTS:
            self._invalid()
        self.events += 1
        try:
            return self._event(_json(data.decode("utf-8")))
        except (ValueError, RecursionError):
            raise self.failure("invalid_stream") from None

    def _event(self, event):
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            self._invalid()
        typ = event["type"]
        if typ == "error":
            raise self.failure("provider_error")
        seq = event.get("sequence_number")
        if not _integer(seq) or (self.sequence is not None and seq <= self.sequence):
            self._invalid()
        self.sequence = seq
        if typ in {"response.created", "response.in_progress", "response.completed", "response.failed", "response.incomplete"}:
            response = event.get("response")
            if not isinstance(response, dict) or not _identifier(response.get("id")):
                self._invalid()
            if typ == "response.created":
                if self.response_id is not None or response.get("status") != "in_progress":
                    self._invalid()
                self.response_id = response["id"]
                return None
            if response["id"] != self.response_id:
                self._invalid()
            if typ == "response.in_progress":
                if response.get("status") != "in_progress" or self.items:
                    self._invalid()
                return None
            self.terminal_usage = _usage(response.get("usage"))
            if typ == "response.failed":
                raise self.failure("provider_error")
            if typ == "response.incomplete":
                detail = response.get("incomplete_details")
                if (self.scope is None and isinstance(detail, dict)
                        and detail.get("reason") == "max_output_tokens"):
                    # Retain only in this decoder. Never return provisional text
                    # through the success channel or include it in logs.
                    text = "".join(p["text"] for r in self.items if r["type"] == "message"
                                   for p in r["parts"].values())
                    if text:
                        self.partial = {"state": "partial", "text": text}
                reason = detail.get("reason") if isinstance(detail, dict) else None
                raise self.failure(_REASONS.get(reason, "incomplete_response") if isinstance(reason, str)
                                   else "incomplete_response")
            return self._complete(response)
        if self.response_id is None or event.get("response_id", self.response_id) != self.response_id:
            self._invalid()
        if typ == "response.output_item.added":
            self._add_item(event)
        elif typ == "response.output_item.done":
            item = event.get("item")
            record = self._item({"output_index": event.get("output_index"),
                                 "item_id": item.get("id") if isinstance(item, dict) else None})
            self._compare_item(item, record)
            record.update(done=True)
            if record["type"] == "reasoning":
                record["item"] = item
        elif typ in {"response.function_call_arguments.delta", "response.function_call_arguments.done"}:
            self._argument(event, typ.endswith(".done"))
        elif typ in {"response.refusal.delta", "response.refusal.done"}:
            raise self.failure("provider_declined")
        elif typ in {"response.content_part.added", "response.content_part.done",
                     "response.output_text.delta", "response.output_text.done"}:
            self._part(event, typ)
        elif typ in {"response.reasoning_summary_part.added", "response.reasoning_summary_part.done",
                     "response.reasoning_summary_text.delta", "response.reasoning_summary_text.done",
                     "response.reasoning_text.delta", "response.reasoning_text.done"}:
            self._item(event, "reasoning")
        else:
            self._invalid()
        return None
