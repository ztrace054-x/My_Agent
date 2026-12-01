import io
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.conversation.auth import HTTPS_COOKIE, LOCAL_COOKIE, session_token
from app.conversation.server import Handler
from app.conversation.store import Problem
from scripts.check_committed_secrets import identify


ORIGIN = "http://127.0.0.1:8001"
VALID_BODY = b'{"example":true}'


def handler(extra=(), *, content=VALID_BODY, length=None):
    headers = Message()
    for name, value in [
        ("Host", "127.0.0.1:8001"),
        ("Origin", ORIGIN),
        ("X-MY-Agent", "1"),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(content)) if length is None else length),
        *extra,
    ]:
        headers[name] = value
    request = Handler.__new__(Handler)
    request.command = "POST"
    request.server = SimpleNamespace(origins={"127.0.0.1:8001": ORIGIN}, secure=False)
    request.headers = headers
    request.rfile = io.BytesIO(content)
    return request


@pytest.mark.parametrize(("name", "value", "expected"), [
    ("Host", "127.0.0.1:8001", "invalid_origin"),
    ("Origin", ORIGIN, "invalid_origin"),
    ("X-MY-Agent", "1", "invalid_csrf"),
])
def test_origin_checks_require_single_unambiguous_header(name, value, expected):
    handler().check()
    with pytest.raises(Problem, match=expected):
        handler([(name, value)]).check()


@pytest.mark.parametrize(("extra", "length", "expected"), [
    ([("Content-Length", str(len(VALID_BODY)))], None, "invalid_json"),
    ([("Content-Type", "application/json")], None, "json_required"),
    ([("Transfer-Encoding", "")], None, "json_required"),
    ([], f"+{len(VALID_BODY)}", "invalid_json"),
    ([], str(len(VALID_BODY) + 1), "invalid_json"),
    ([], "9" * 6000, "request_size"),
])
def test_json_requires_one_exact_bounded_content_length(extra, length, expected):
    assert handler().body() == {"example": True}
    with pytest.raises(Problem, match=expected):
        handler(extra, length=length).body()


def test_json_requires_utf8():
    with pytest.raises(Problem, match="invalid_json"):
        handler(content='{"example":true}'.encode("utf-16")).body()


@pytest.mark.parametrize(("name", "secure"), [(LOCAL_COOKIE, False), (HTTPS_COOKIE, True)])
def test_ambiguous_owner_cookie_is_rejected(name, secure):
    token = "A" * 43
    other = "B" * 43
    assert session_token(f"theme=dark; {name}={token}", secure) == token
    assert session_token(f"{name}={other}; {name}={token}", secure) is None
    request = handler([("Cookie", f"{name}={token}"), ("Cookie", "theme=dark")])
    request.server.secure = secure
    assert request.token() is None


def test_http_parser_errors_do_not_reflect_request_content():
    request = handler()
    request.reply = Mock()
    request.send_error(501, "synthetic-sensitive-request", "synthetic-sensitive-input")
    request.reply.assert_called_once_with(501, {"error": "invalid_http_request"})
    assert request.close_connection
    assert request.version_string() == "SORA"


def test_credential_rules_detect_synthetic_patterns_only_by_name():
    sample = b" ".join((b"AI" + b"za" + b"Z" * 34 + b"-",
                        b"gh" + b"p_" + b"Z" * 36,
                        b"-----BEGIN " + b"PRIVATE KEY-----\n" + b"Z" * 40))
    assert set(identify(sample)) == {"google_api_key", "github_token", "private_key"}
    assert not identify(b"synthetic-key and GEMINI_API_KEY=replace-me")
