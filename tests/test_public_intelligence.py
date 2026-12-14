"""Exercise owner approval and keyless lookups with local HTTP and synthetic HTTPS."""
import json
from email.message import Message
from time import monotonic
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from app.conversation.public_intelligence import MAX_BYTES, PublicIntelligence
from app.conversation.providers import ChatCompletions, Config
from app.conversation.research_web import public_address
from test_owner_auth import PASSWORD, service  # noqa: F401

ROUTE = "public-intelligence"


@pytest.fixture
def wire(monkeypatch):
    transport = MagicMock()
    tls = Mock()
    monkeypatch.setattr("app.conversation.research_web.http.client.HTTPSConnection", transport)
    monkeypatch.setattr("app.conversation.research_web.connect_tls", tls)
    # public_connection uses closing(), so it passes the constructed object directly.
    conn = transport.return_value
    response = conn.getresponse.return_value.__enter__.return_value
    response.status = 200
    response.headers = Message()
    response.headers["Content-Type"] = "application/json"
    response.getheader.side_effect = response.headers.get
    return transport, tls, conn, response


def approval(source, **parameters):
    return {"source": source, "approved_source": source, "parameters": parameters}


def login(req):
    status, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    assert status == 200
    return cookie


def test_disabled_mismatched_unapproved_and_unsafe_inputs_never_connect(service, monkeypatch, wire):
    transport, _, _, _ = wire
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", "crossref")
    _, provider, req = service()
    assert req("GET", ROUTE)[0] == 401
    cookie = login(req)
    status, _, raw = req("GET", ROUTE, cookie=cookie)
    assert status == 200
    assert {row["source"]: row["status"] for row in json.loads(raw)["sources"]} == {
        "crossref": "enabled_unprobed", "npm": "disabled", "open-meteo": "disabled",
        "frankfurter": "disabled", "github": "disabled", "github-repo": "disabled",
    }
    valid = approval("crossref", doi="10.9999/test")
    checks = [
        (401, valid, None, {}),
        (403, valid, cookie, {"Origin": "https://example.invalid"}),
        (403, valid, cookie, {"X-MY-Agent": "0"}),
        (403, {"source": "crossref", "parameters": valid["parameters"]}, cookie, {}),
        (403, dict(valid, approved_source="npm"), cookie, {}),
        (400, approval("https://example.invalid", doi="10.9999/test"), cookie, {}),
        (404, approval("npm", package="fixture"), cookie, {}),
        (400, dict(valid, context="private"), cookie, {}),
        (400, approval("crossref", doi="10.9999/a/../test"), cookie, {}),
        (400, approval("crossref", doi="10.9999/test?mailto=private"), cookie, {}),
        (400, approval("crossref", doi="10.9999/%2f"), cookie, {}),
    ]
    for expected, body, auth, headers in checks:
        assert req("POST", ROUTE, body, auth, headers)[0] == expected
    transport.assert_not_called()
    assert provider.calls == 0


def test_keyless_projections_use_shared_worker_and_never_dispatch_or_store(service, monkeypatch, wire):
    transport, tls, conn, response = wire
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", "crossref,npm,open-meteo,frankfurter")
    provider = ChatCompletions(Config("Gemini", "fixture", "", ""))
    server, _, req = service(provider=provider)
    send_model = Mock(side_effect=AssertionError("unexpected inference"))
    monkeypatch.setattr(provider, "stream", send_model)
    cookie = login(req)
    rows = [
        (approval("crossref", doi="10.9999/SORA;fixture"), "api.crossref.org",
         "/works/10.9999/SORA%3Bfixture",
         {"message": {"DOI": "10.9999/sora;fixture", "title": ["Fixture\u202e title"],
                      "URL": "http://127.0.0.1/", "abstract": "discard me",
                      "published": {"date-parts": [[2025]]}}},
         {"doi": "10.9999/SORA;fixture", "title": "Fixture title", "publication_year": 2025},
         "https://doi.org/10.9999/SORA%3Bfixture"),
        (approval("npm", package="@fixture/tool"), "registry.npmjs.org", "/@fixture%2Ftool/latest",
         {"name": "@fixture/tool", "version": "1.2.3", "license": "MIT",
          "scripts": {"preinstall": "discard me"}, "dist": {"tarball": "discard me"}},
         {"package": "@fixture/tool", "latest_version": "1.2.3", "declared_license": "MIT"},
         "https://www.npmjs.com/package/@fixture/tool"),
        (approval("open-meteo", latitude="12.50", longitude="-34.10"), "api.open-meteo.com",
         "/v1/forecast",
         {"utc_offset_seconds": 0, "current": {"time": "2025-01-06T12:15",
          "temperature_2m": 11.5, "relative_humidity_2m": 62, "wind_speed_10m": 3.8},
          "current_units": {"temperature_2m": "°C", "relative_humidity_2m": "%", "wind_speed_10m": "km/h"}},
         {"model_time": "2025-01-06T12:15:00+00:00", "temperature_c": 11.5,
          "relative_humidity_percent": 62, "wind_speed_kmh": 3.8},
         "https://open-meteo.com/"),
        (approval("frankfurter", base="EUR", quote="USD", amount="2.5"), "api.frankfurter.dev",
         "/v2/rate/eur/usd", {"base": "EUR", "quote": "USD", "rate": 1.234, "date": "2025-01-06"},
         {"base": "EUR", "quote": "USD", "rate_date": "2025-01-06", "rate": "1.234",
          "amount": "2.5", "converted": "3.0850"}, "https://frankfurter.dev/"),
    ]
    for body, host, path, upstream, record, citation in rows:
        response.read.return_value = json.dumps(upstream).encode()
        status, _, raw = req("POST", ROUTE, body, cookie)
        assert status == 200, raw
        result = json.loads(raw)
        assert result.pop("retrieved_at").endswith("+00:00")
        assert result == {"source": body["source"], "source_url": citation,
                          "untrusted": True, "record": record}
        assert transport.call_args.args == (host, 443)
        assert tls.call_args.args[0] is conn
        assert conn._create_connection.keywords == {"address_allowed": public_address}
        method, target = conn.request.call_args.args
        assert method == "GET" and urlsplit(target).path == path
        assert conn.request.call_args.kwargs.keys() == {"headers"}
        assert conn.request.call_args.kwargs["headers"].keys() == {"Accept", "User-Agent"}
        if body["source"] == "open-meteo":
            assert parse_qs(urlsplit(target).query) == {
                "latitude": ["12.50"], "longitude": ["-34.10"], "timezone": ["GMT"],
                "temperature_unit": ["celsius"], "wind_speed_unit": ["kmh"],
                "current": ["temperature_2m,relative_humidity_2m,wind_speed_10m"],
            }
        else:
            assert not urlsplit(target).query
        response.read.assert_called_with(MAX_BYTES + 1)
        assert req("POST", ROUTE, body, cookie)[0] == 429
    assert transport.call_count == len(rows)
    send_model.assert_not_called()
    assert not server.engine.active
    with server.engine.store.tx(False) as db:
        for table in ("messages", "model_usage"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("status, extra_headers, raw, error_status, code", [
    (302, {"Location": "http://127.0.0.1/"}, b"", 502, "public_source_http_error"),
    (404, {}, b"", 404, "public_record_not_found"),
    (422, {}, b"", 422, "public_source_rejected_lookup"),
    (429, {"Retry-After": "300"}, b"", 429, "public_source_rate_limited"),
    (503, {"Retry-After": "300"}, b"", 503, "public_source_unavailable"),
    (200, {"Content-Encoding": "gzip"}, b"", 502, "invalid_public_response"),
    (200, {}, b" " * (MAX_BYTES + 1), 502, "public_response_limit"),
    (200, {}, b'{"name":"fixture","name":"other"}', 502, "invalid_public_response"),
    (200, {}, b'{"name":"other","version":"1.0.0"}', 502, "invalid_public_response"),
    (200, {}, TimeoutError("upstream body"), 504, "public_source_timeout"),
])
def test_failure_closes_connection_without_redirect_retry_or_leaking_body(
        service, monkeypatch, wire, status, extra_headers, raw, error_status, code):
    transport, _, conn, response = wire
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", "npm")
    server, _, req = service()
    cookie = login(req)
    response.status = status
    for key, value in extra_headers.items():
        response.headers[key] = value
    if isinstance(raw, Exception):
        response.read.side_effect = raw
    else:
        response.read.return_value = raw
    request = approval("npm", package="fixture")
    result, _, payload = req("POST", ROUTE, request, cookie)
    assert (result, json.loads(payload)) == (error_status, {"error": code})
    conn.close.assert_called_once()
    if status != 200 or extra_headers:
        response.read.assert_not_called()
    if status in {429, 503}:
        # Advance past the ordinary source interval while inside Retry-After.
        later = monotonic() + 30
        monkeypatch.setattr("app.conversation.public_intelligence.monotonic", lambda: later)
        assert req("POST", ROUTE, request, cookie)[0] == 429
    transport.assert_called_once()
    assert not server.engine.active


def test_lookup_respects_shared_worker_capacity(service, monkeypatch, wire):
    transport, _, _, _ = wire
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", "npm")
    server, _, req = service()
    cookie = login(req)
    engine = server.engine
    monkeypatch.setattr(engine, "max_workers", 1)
    with engine.read_only_control(5, lambda: None):
        status, _, raw = req("POST", ROUTE, approval("npm", package="fixture"), cookie)
    assert (status, json.loads(raw)) == (429, {"error": "capacity"})
    assert not engine.public_intelligence.next_request
    transport.assert_not_called()


def test_invalid_source_configuration_fails_closed(monkeypatch):
    monkeypatch.delenv("SORA_PUBLIC_API_SOURCES", raising=False)
    assert PublicIntelligence.from_env().enabled == frozenset()
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", "crossref,https://example.invalid")
    with pytest.raises(ValueError, match="Invalid SORA_PUBLIC_API_SOURCES"):
        PublicIntelligence.from_env()


def test_github_limit_applies_to_both_reads(service, wire, monkeypatch):
    transport, _, _, response = wire
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", "github,github-repo")
    server, provider, req = service()
    cookie = login(req)
    response.status = 403
    response.headers["X-RateLimit-Remaining"] = "0"
    response.headers["Retry-After"] = "120"
    repo = {"repository": "example/demo"}
    status, _, body = req("POST", ROUTE, approval("github-repo", **repo), cookie)
    assert status == 429 and json.loads(body)["error"] == "public_source_rate_limited"
    later = monotonic() + 90
    monkeypatch.setattr("app.conversation.public_intelligence.monotonic", lambda: later)
    file = approval("github", **repo, path="README.md", commit="a"*40)
    status, _, body = req("POST", ROUTE, file, cookie)
    assert status == 429 and json.loads(body)["error"] == "public_source_cooldown"
    transport.assert_called_once()
    assert provider.calls == 0 and not server.engine.active


@pytest.mark.parametrize("change", [
    {"path": "other"}, {"html_url": "https://example.invalid/"}, {"type": "dir"},
    {"sha": "f"*40}, {"size": True}, {"encoding": "none"}, {"target": "alternate"},
    {"submodule_git_url": "fixture"}, {"content": "%%%"}, {"content": "AA=="},
])
def test_malformed_github_response(change):
    from app.conversation.public_intelligence import github_record
    ref = "b"*40
    data = dict(path="README.md", type="file", encoding="base64", content="", size=0,
                sha="e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
                html_url=f"https://github.com/example/demo/blob/{ref}/README.md")
    inputs = ("example/demo", "README.md", ref)
    assert github_record(data, inputs)[0]["bytes"] == 0
    with pytest.raises(ValueError):
        github_record(data | change, inputs)


def test_github_metadata_and_wrong_repository():
    from app.conversation.public_intelligence import github_repo_record
    payload = dict(full_name="Example/Demo", html_url="https://github.com/Example/Demo", private=False,
                   default_branch="main", archived=False, language="Python", owner={"login": "discard"})
    row, url = github_repo_record(payload, "example/demo")
    assert row == dict(repository="Example/Demo", default_branch="main", archived=False, language="Python")
    assert url == payload["html_url"]
    for bad in [{"private": True}, {"full_name": "example/other"}, {"html_url": "https://example.invalid"}]:
        with pytest.raises(ValueError):
            github_repo_record(payload | bad, "example/demo")
