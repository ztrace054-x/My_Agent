"""Owner HTTP admission, resume, denial and non-disclosure with supplied snapshots."""
import base64
import json
from uuid import uuid4

import pytest

from test_owner_auth import service
from test_public_intelligence import login


def step(name, tool, parameter="", raw=b"", needs=()):
    return dict(key=name, tool=tool, parameter=parameter, resource="example.csv",
                content=base64.b64encode(raw).decode(), needs=list(needs))


def example():
    raw = "মূল্য\n২\n৪\n৬\n".encode()
    return dict(plan=dict(project="alpha", task=str(uuid4()), steps=[
        step("stats", "csv_statistics", "মূল্য", raw),
        step("hash", "sha256", raw=raw, needs=["stats"]),
        step("report", "report", "json", needs=["stats", "hash"])]))


def post(req, cookie, action, data):
    status, _, body = req("POST", "local-tasks/"+action, data, cookie)
    return status, json.loads(body)


def test_approved_local_flow_and_reuse(service):
    server, provider, req = service()
    data = example()
    assert post(req, None, "preview", data)[0] == 401
    cookie = login(req)
    status, preview = post(req, cookie, "preview", data)
    assert status == 200 and preview["state"] == "awaiting_authorization"
    identity = {"approval_id": preview["approval_id"]}
    request = data | identity
    for approval in [False, "reuse", 1, None]:
        assert post(req, cookie, "execute", request | {"approve": approval})[0] in (400, 403)
    status, result = post(req, cookie, "execute", request | {"approve": True})
    assert status == 200 and result["state"] == "completed" and not result["authorization_reused"]
    sources = result["outputs"]["report"]["result"]["sources"]
    assert sources["stats"]["result"]["mean"] == "4"
    assert sources["hash"]["result"]["sha256"] == preview["steps"][0]["sha256"]
    assert post(req, cookie, "execute", request | {"approve": False})[0] == 400
    status, replay = post(req, cookie, "execute", request | {"approve": "reuse"})
    assert status == 200 and replay["authorization_reused"] and replay["outputs"] == {}
    assert replay["state"] == "completed" and replay["result_available"] is False
    assert set(replay["reused"]) == set(result["receipts"]) and replay["receipts"] == result["receipts"]
    assert post(req, cookie, "revoke", identity)[0] == 200
    assert post(req, cookie, "execute", request | {"approve": True})[0] == 403
    assert provider.calls == 0
    with server.engine.store.tx(False) as db:
        row = db.execute("SELECT * FROM local_tasks").fetchone()
        assert "example.csv" not in str(dict(row)) and "মূল্য" not in str(dict(row))
        assert not db.execute("SELECT 1 FROM messages").fetchone()


@pytest.mark.parametrize("field", ["session", "task", "project", "content", "resource", "parameter",
                                   "destination", "provider", "model", "disclosure", "extra"])
def test_changed_scope_denied_before_work(service, field, monkeypatch):
    server, provider, req = service()
    cookie = login(req)
    data = example()
    _, preview = post(req, cookie, "preview", data)
    body = data | dict(approval_id=preview["approval_id"], approve=True)
    if field in ("content", "resource", "parameter"):
        body["plan"]["steps"][0][field] = "YQ=="
    elif field == "session":
        cookie = login(req)
    else:
        body["plan"][field] = "new"
    calls = []
    monkeypatch.setattr(server.engine.local_tasks, "_execute", lambda *args: calls.append(1))
    assert post(req, cookie, "execute", body)[0] in (400, 403)
    assert not calls and not provider.calls


@pytest.mark.parametrize("tool", ["inspect-source", "file-sha256", "knowledge", "memory", "pdf", "shell",
                                  "github-repo", "github-source", "documentation"])
def test_snapshot_route_has_no_ambient_authority(service, tool):
    server, provider, req = service()
    data = example()
    data["plan"]["steps"][0]["tool"] = tool
    assert post(req, login(req), "preview", data)[0] == 400
    assert not provider.calls
