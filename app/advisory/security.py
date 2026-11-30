"""Fail-closed final-byte secret tripwires for requests and responses."""

import re

from app.advisory.errors import RequestError, ResponseError

# Test sentinels make the boundary observable without using real credentials.
_FORBIDDEN_SENTINEL = re.compile(rb"(?i)(?:FORBIDDEN|TEST_ONLY)[_-]SECRET(?:[_-][A-Z0-9]+)*")
_ASSIGNMENT = re.compile(
    rb"(?i)\b(?:api[_ -]?key|password|passwd|pwd|token|secret|client[_ -]?secret|"
    rb"authorization|access[_ -]?token|refresh[_ -]?token)[\"']?\s*[:=]\s*"
    rb"(?:\"[^\"\n]{8,}\"|'[^'\n]{8,}'|[A-Za-z0-9._~+/=-]{12,})"
)
_BEARER = re.compile(rb"(?i)\b(?:bearer|basic)[ \t]+[a-z0-9._~+/=-]+")
_TOKEN = re.compile(
    rb"(?<![\w-])(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16})(?![\w-])"
)
_JWT = re.compile(rb"(?<![\w.-])eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*(?![\w.-])")


def contains_secret_marker(payload: bytes) -> bool:
    if type(payload) is not bytes:
        return True
    return any(pattern.search(payload) is not None for pattern in (
        _FORBIDDEN_SENTINEL, _ASSIGNMENT, _BEARER, _TOKEN, _JWT,
    ))


def require_clean_request_bytes(payload: bytes) -> None:
    if contains_secret_marker(payload):
        raise RequestError("secret_marker_detected")


def require_clean_response_bytes(payload: bytes) -> None:
    if contains_secret_marker(payload):
        raise ResponseError("secret_marker_detected")
