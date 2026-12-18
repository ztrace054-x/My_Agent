"""Request-local contracts for a fixed set of bounded, pure local tools.

A scope is built by trusted application code, never from a model proposal.
The caller supplies its current authorization and cancellation checks and calls
execute only after successful transport termination (or a local request).
No scope grants permission to send execution results to an external provider.
"""
import csv
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
import json
import re
from threading import Lock
from types import MappingProxyType
from typing import Callable

from app.core.config import reject_constant, unique_object

from .artifact_adapters import InvalidArtifact, MAX_ARTIFACT_BYTES, MAX_ROWS, csv_reader
from .calculator import MAX_EXPRESSION, TRANSLATE, compute

MAX_ARGUMENT_BYTES = 1024
MAX_RESULT_BYTES = 512
_CALL_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_OPAQUE_REF = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_DECIMAL = re.compile(r"[+-]?[0-9]{1,18}(?:\.[0-9]{1,18})?")
_NUMBER_RESULT = re.compile(r"-?[0-9]{1,60}(?:\.[0-9]{1,60}|/[1-9][0-9]{0,59})?")
_SHA256 = re.compile(r"[0-9a-f]{64}")


class ToolRejected(ValueError):
    """A stable, content-free tool error."""

    @property
    def code(self):
        return str(self)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    version: int
    purpose: str
    inputs: tuple[str, ...]
    output: tuple[str, ...]
    provider_offerable: bool
    permission: str
    limits: str
    disclosure: str
    network: bool = False
    side_effects: bool = False
    cancellation: str = "Check before execution and before releasing a receipt."


REGISTRY = MappingProxyType({
    "calculate": ToolDefinition(
        "calculate", 1, "Exact arithmetic.", ("expression",), ("value",), True,
        "A trusted owner task with the exact pinned arithmetic expression.",
        "120 characters; bounded evaluator; one invocation per task receipt.",
        "Only the owner-pinned expression is offerable; a result is not consent to transmit.",
    ),
    "mean": ToolDefinition(
        "mean", 1, "Exact arithmetic mean.", ("values",), ("value",), True,
        "Owner-approved list of decimal integers.", "2 to 16 integers, 120 UTF-8 bytes.",
        "Only the pinned list is offered. Result remains local.",
    ),
    "csv_statistics": ToolDefinition(
        "csv_statistics", 1, "Exact single-column statistics over supplied CSV bytes.",
        ("source_ref", "column"), ("count", "mean", "min", "max", "range", "source_sha256"), False,
        "A current local read grant over an owner-supplied document and selected column.",
        "480 KiB, 250 rows, 32 columns; bounded decimal values; one invocation per task receipt.",
        "Local-only. No path resolution, raw cells, nonnumeric columns or provider schema.",
    ),
})


@dataclass(frozen=True)
class ToolScope:
    definition: ToolDefinition
    _arguments: tuple[tuple[str, str], ...] = field(repr=False)
    _raw: bytes | None = field(default=None, repr=False)

    def wire_function(self):
        """Return a fresh strict function definition, without broadening its input."""
        if not self.definition.provider_offerable:
            raise ToolRejected("provider_unsupported_capability")
        return {
            "name": self.definition.name, "description": self.definition.purpose,
            "strict": True, "parameters": {
                "type": "object", "additionalProperties": False,
                "required": list(self.definition.inputs),
                "properties": {key: {"type": "string", "enum": [value]}
                               for key, value in self._arguments},
            },
        }


def calculator_scope(expression):
    """Pin already-normalized arithmetic captured from an authorized owner task."""
    if type(expression) is not str or not 0 < len(expression) <= MAX_EXPRESSION:
        raise ToolRejected("invalid_tool_arguments")
    return ToolScope(REGISTRY["calculate"], (("expression", expression),))


def mean_request(text, *, roundtrip=False):
    prefix = "/verify-mean-roundtrip" if roundtrip else "/verify-mean"
    match = re.fullmatch(prefix + r"(?:\s+(.*))?", text.strip().lstrip("\ufeff").strip(), re.I | re.S)
    return (match[1] or "") if match else None


def mean_scope(values):
    if (type(values) is not str or len(values.encode()) > 120
            or not re.fullmatch(r"-?[0-9০-৯]{1,18}(?:,-?[0-9০-৯]{1,18}){1,15}", values)):
        raise ToolRejected("invalid_tool_arguments")
    return ToolScope(REGISTRY["mean"], (("values", values),))


def csv_scope(source_ref, column, raw):
    """Pin a locally resolved immutable document snapshot, not a filename or URL."""
    if (type(source_ref) is not str or not _OPAQUE_REF.fullmatch(source_ref)
            or type(column) is not str or not 0 < len(column) <= 120
            or column != column.strip() or any(c in column for c in "\r\n\x00")
            or type(raw) is not bytes or not 0 < len(raw) <= MAX_ARTIFACT_BYTES):
        raise ToolRejected("invalid_tool_arguments")
    try:
        column.encode("utf-8")
    except UnicodeError:
        raise ToolRejected("invalid_tool_arguments") from None
    return ToolScope(REGISTRY["csv_statistics"], (("source_ref", source_ref), ("column", column)), raw)


def _csv_statistics(raw, column):
    values = []
    try:
        reader = csv_reader(raw.decode("utf-8-sig"))
        header = tuple(value.strip() for value in next(reader, []))
        if not 1 <= len(header) <= 32 or not all(header) or len(set(header)) != len(header):
            raise ToolRejected("invalid_csv")
        if column not in header:
            raise ToolRejected("csv_column_missing")
        index = header.index(column)
        for number, row in enumerate(reader, 1):
            if number > MAX_ROWS:
                raise ToolRejected("csv_limit")
            if len(row) != len(header):
                raise ToolRejected("invalid_csv")
            value = row[index].strip().translate(TRANSLATE)
            if not _DECIMAL.fullmatch(value):
                raise ToolRejected("invalid_csv_number")
            values.append(Fraction(value))
    except (InvalidArtifact, UnicodeError, csv.Error):
        raise ToolRejected("invalid_csv") from None
    if not values:
        raise ToolRejected("csv_no_rows")
    low, high = min(values), max(values)
    return {"count": len(values), "min": str(low), "max": str(high),
            "mean": str(sum(values) / len(values)), "range": str(high - low),
            "source_sha256": sha256(raw).hexdigest()}


def _validate_output(definition, value):
    if type(value) is not dict or set(value) != set(definition.output):
        raise ToolRejected("invalid_tool_output")
    number_keys = ("value",) if definition.output == ("value",) else ("min", "max", "mean", "range")
    if any(type(value[key]) is not str or not _NUMBER_RESULT.fullmatch(value[key]) for key in number_keys):
        raise ToolRejected("invalid_tool_output")
    if definition.name == "csv_statistics" and (
            type(value["count"]) is not int or not 1 <= value["count"] <= MAX_ROWS
            or type(value["source_sha256"]) is not str or not _SHA256.fullmatch(value["source_sha256"])):
        raise ToolRejected("invalid_tool_output")
    output = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    if len(output) > MAX_RESULT_BYTES:
        raise ToolRejected("invalid_tool_output")
    return output


@dataclass(frozen=True)
class ToolCall:
    name: str
    call_id: str
    arguments_json: str = field(repr=False)


@dataclass(frozen=True)
class ToolReceipt:
    name: str
    version: int
    call_id: str
    _output: str = field(repr=False)

    def result(self):
        """Read a local copy, not an authorization to transmit its contents."""
        return json.loads(self._output)


class ToolRun:
    """At most one local invocation; identical replay reuses the checked receipt."""

    def __init__(self, scope: ToolScope, *, authorized: Callable[[], bool], cancelled: Callable[[], bool]):
        if REGISTRY.get(scope.definition.name) is not scope.definition:
            raise ToolRejected("invalid_tool_call")
        self._scope = scope
        self._authorized = authorized
        self._cancelled = cancelled
        self._attempted = None
        self._receipt = None
        self._lock = Lock()

    def _check(self):
        if self._cancelled():
            raise ToolRejected("tool_cancelled")
        if self._authorized() is not True:
            raise ToolRejected("tool_permission_denied")

    def execute(self, name, call_id, arguments_json, *, terminal):
        if terminal is not True:
            raise ToolRejected("incomplete_stream")
        if (type(name) is not str or name != self._scope.definition.name
                or type(call_id) is not str or not _CALL_ID.fullmatch(call_id)
                or type(arguments_json) is not str or len(arguments_json) > MAX_ARGUMENT_BYTES):
            raise ToolRejected("invalid_tool_call")
        try:
            if len(arguments_json.encode("utf-8")) > MAX_ARGUMENT_BYTES:
                raise ValueError
            args = json.loads(arguments_json, object_pairs_hook=unique_object, parse_constant=reject_constant)
        except (ValueError, RecursionError):
            raise ToolRejected("invalid_tool_arguments") from None
        with self._lock:
            self._check()
            if self._attempted is not None and self._attempted != call_id:
                raise ToolRejected("tool_budget_exhausted")
            if type(args) is not dict or args != dict(self._scope._arguments):
                raise ToolRejected("tool_call_conflict" if self._attempted else "invalid_tool_arguments")
            if self._receipt is not None:
                return self._receipt
            if self._attempted is not None:
                raise ToolRejected("tool_budget_exhausted")
            self._attempted = call_id
            if name == "calculate":
                try:
                    value = {"value": compute(args["expression"])}
                except ValueError as error:
                    code = "division_by_zero" if str(error) == "division_by_zero" else "invalid_arithmetic"
                    raise ToolRejected(code) from None
            elif name == "mean":
                items = args["values"].translate(TRANSLATE).split(",")
                value = {"value": str(Fraction(sum(map(int, items)), len(items)))}
            else:
                value = _csv_statistics(self._scope._raw, args["column"])
            output = _validate_output(self._scope.definition, value)
            self._check()
            self._receipt = ToolReceipt(name, self._scope.definition.version, call_id, output)
            return self._receipt
