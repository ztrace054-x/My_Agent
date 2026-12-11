"""Held-out local owner workflows: private progress and public lookup stay independent."""
import json

import pytest

from test_owner_auth import service  # noqa: F401
from test_public_intelligence import login, wire  # noqa: F401

CASES = [
    ("catalog", "crossref", "Please look up DOI 10.1234/pine-record",
     {"doi": "10.1234/pine-record"}, "api.crossref.org", "/works/10.1234/pine-record",
     {"message": {"DOI": "10.1234/pine-record", "title": ["Public pine specimen"]}},
     {"doi": "10.1234/pine-record", "title": "Public pine specimen", "publication_year": None}),
    ("build", "npm", "What's the latest npm version of @synthetic/field-notes?",
     {"package": "@synthetic/field-notes"}, "registry.npmjs.org", "/@synthetic%2Ffield-notes/latest",
     {"name": "@synthetic/field-notes", "version": "3.12.4", "license": "MIT"},
     {"package": "@synthetic/field-notes", "latest_version": "3.12.4", "declared_license": "MIT"}),
    ("travel", "frankfurter", "Please convert 0.75 CAD to JPY",
     {"base": "CAD", "quote": "JPY", "amount": "0.75"}, "api.frankfurter.dev", "/v2/rate/cad/jpy",
     {"base": "CAD", "quote": "JPY", "rate": 110.5, "date": "2026-02-04"},
     {"base": "CAD", "quote": "JPY", "amount": "0.75", "rate": "110.5",
      "converted": "82.875", "rate_date": "2026-02-04"}),
]


@pytest.mark.parametrize("project,source,query,params,host,target,fixture,record", CASES)
def test_approved_lookup_and_private_progress_preserve_separate_state(
        project, source, query, params, host, target, fixture, record, service, monkeypatch, wire):
    monkeypatch.setenv("SORA_PUBLIC_API_SOURCES", source)
    transport, _, conn, response = wire
    response.read.return_value = json.dumps(fixture).encode()
    server, provider, request = service()
    cookie = login(request)
    engine = server.engine
    own = f"Synthetic owner-only plan for {project}."
    other = "Synthetic unrelated workshop plan."
    ident = engine.memory.save("task", project, "recorded-task", own, confirmed=True,
                               planning={"state": "done"})
    engine.memory.save("task", "other-project", "unrelated-task", other, confirmed=True,
                       planning={"state": "done"})

    def progress():
        code, _, body = request("POST", "productivity/review",
                                 {"query": f"What have we completed for project {project}?"}, cookie)
        assert code == 200
        value = json.loads(body)
        assert value["project"] == project and value["advisory_only"]
        assert [row["id"] for row in value["recent_tasks"]] == [ident]
        assert other not in json.dumps(value)
        # Read time changes on each poll; compare the private projection itself.
        assert value.pop("as_of").endswith("+00:00")
        return value

    before = progress()
    code, _, body = request("POST", "public-intelligence/preview", {"text": query}, cookie)
    assert code == 200
    preview = json.loads(body)
    assert preview["host"] == host and preview["source"] == source
    assert preview["parameters"] == params
    assert progress() == before
    transport.assert_not_called()

    approval = {"approval_id": preview["approval_id"], "approve": True}
    code, _, body = request("POST", "public-intelligence/execute", approval, cookie)
    assert code == 200
    result = json.loads(body)
    assert result["source"] == source and result["untrusted"]
    assert result["record"] == record
    assert transport.call_count == 1 and transport.call_args.args == (host, 443)
    assert 0 < transport.call_args.kwargs["timeout"] <= 4
    assert conn.request.call_args.args == ("GET", target)
    assert all(marker not in str(conn.request.call_args) + str(preview) + str(result)
               for marker in (own, other))
    assert request("POST", "public-intelligence/execute", approval, cookie)[0] == 409
    conn.request.assert_called_once()
    assert progress() == before
    assert json.loads(request("GET", "conversations", cookie=cookie)[2]) == []
    assert provider.calls == 0
