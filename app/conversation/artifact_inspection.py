"""Deterministic inspection of approved artifact bytes. Emit counters only."""
import ast
import re
from typing import TypedDict

from .artifact_adapters import har_transactions, json_document, mapping


class SourceSummary(TypedDict):
    lines: int
    imports: int
    bare_exception_handlers: int
    assert_statements: int


def source(data: bytes, _path: str) -> SourceSummary:
    tree = ast.parse(data.decode("utf-8"))
    counts = SourceSummary(lines=data.count(b"\n") + int(bool(data) and not data.endswith(b"\n")),
                           imports=0, bare_exception_handlers=0, assert_statements=0)
    for node in ast.walk(tree):
        counts["imports"] += isinstance(node, (ast.Import, ast.ImportFrom))
        counts["bare_exception_handlers"] += isinstance(node, ast.ExceptHandler) and node.type is None
        counts["assert_statements"] += isinstance(node, ast.Assert)
    return counts


class DependencySummary(TypedDict):
    declarations: int
    exact_pins: int
    other_declarations: int


PYTHON_PIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\s*==\s*[0-9]+(?:\.[0-9]+)*")
NPM_PIN = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")


def dependencies(data: bytes, path: str) -> DependencySummary:
    if path.rsplit("/", 1)[-1].lower() == "package.json":
        obj = mapping(json_document(data.decode("utf-8")))
        specs = [spec for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
                 for spec in mapping(obj.get(key, {})).values()]
        if any(type(spec) is not str for spec in specs):
            raise ValueError("invalid_manifest")
        pins = sum(NPM_PIN.fullmatch(spec) is not None for spec in specs)
    else:
        specs = [line.partition("#")[0].strip() for line in data.decode("utf-8").splitlines()]
        specs = [line for line in specs if line]
        pins = sum(PYTHON_PIN.fullmatch(spec) is not None for spec in specs)
    return DependencySummary(declarations=len(specs), exact_pins=pins, other_declarations=len(specs) - pins)


class ConfigSummary(TypedDict):
    recognized_boolean_settings: int
    debug_enabled: int
    tls_verification_disabled: int
    secure_cookies_disabled: int


def configuration(data: bytes, _path: str) -> ConfigSummary:
    obj = mapping(json_document(data.decode("utf-8")))
    recognized = sum(type(obj.get(key)) is bool for key in ("debug", "verify_tls", "secure_cookies"))
    return ConfigSummary(recognized_boolean_settings=recognized, debug_enabled=int(obj.get("debug") is True),
                         tls_verification_disabled=int(obj.get("verify_tls") is False),
                         secure_cookies_disabled=int(obj.get("secure_cookies") is False))


class HttpSummary(TypedDict):
    transactions: int
    unavailable_status: int
    redirects: int
    client_errors: int
    server_errors: int


def http(data: bytes, _path: str) -> HttpSummary:
    counts = HttpSummary(transactions=0, unavailable_status=0, redirects=0, client_errors=0, server_errors=0)
    for _, _, status in har_transactions(mapping(json_document(data.decode("utf-8")))):
        counts["transactions"] += 1
        counts["unavailable_status"] += status == 0
        counts["redirects"] += 300 <= status < 400
        counts["client_errors"] += 400 <= status < 500
        counts["server_errors"] += 500 <= status < 600
    return counts


class LogSummary(TypedDict):
    events: int
    authentication_failures: int
    access_denials: int
    account_lockouts: int
    unclassified_events: int


def security_log(data: bytes, _path: str) -> LogSummary:
    counts = LogSummary(events=0, authentication_failures=0, access_denials=0,
                        account_lockouts=0, unclassified_events=0)
    events = {"authentication_failure": "authentication_failures", "access_denied": "access_denials",
              "account_locked": "account_lockouts"}
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        event = mapping(json_document(line)).get("event")
        if type(event) is not str:
            raise ValueError("invalid_log_event")
        counts["events"] += 1
        counts[events.get(event, "unclassified_events")] += 1
    return counts
