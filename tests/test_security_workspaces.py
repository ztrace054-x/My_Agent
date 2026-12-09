from contextlib import closing
from datetime import datetime, timezone
import hashlib
import http.client
import json
from threading import Thread
from unittest.mock import patch

import pytest

from app.conversation.auth import auth_path, initialize
from app.conversation.security_workspaces import Workspaces
from app.conversation.server import make_server
from app.conversation.store import Problem, Store

FUTURE = "2099-01-01T00:00:00Z"


def grant(target, **overrides):
    return dict({"target": target, "written_permission": "Written permission from asset owner",
                 "rules_of_engagement": "Read-only review of owner-supplied material",
                 "expires": FUTURE, "operations": ["assessment_plan"], "approve": True}, **overrides)


def test_scope_is_project_target_operation_and_time_bound(tmp_path):
    ws = Workspaces(Store(tmp_path / "chat.sqlite"))
    first = ws.create({"kind": "pentest", "name": "First"})["id"]
    second = ws.create({"kind": "bug_bounty", "name": "Second"})["id"]
    target = ws.add(first, "target", {"host": "EXAMPLE.ORG."})["id"]
    assert ws.get(first, target)["data"]["host"] == "example.org"
    request = {"target": target, "operation": "assessment_plan"}
    assert ws.scope(first, request)["reason"] == "authorization_required"
    plan = {"target": target, "title": "Manual review", "notes": "Review the supplied report."}
    with pytest.raises(Problem, match="authorization_required"):
        ws.add(first, "plan", plan)
    with pytest.raises(Problem, match="not_found"):
        ws.scope(second, request)
    with pytest.raises(Problem, match="not_found"):
        ws.add(second, "authorization", grant(target))
    with pytest.raises(Problem, match="invalid_workspace_authorization"):
        ws.add(first, "authorization", grant(target, approve=False))
    with pytest.raises(Problem, match="invalid_workspace_authorization"):
        ws.add(first, "authorization", grant(target, operations=["scan"]))
    authorization = ws.add(first, "authorization", grant(target))
    assert ws.add(first, "plan", plan)["data"]["authorization"] == authorization["id"]
    assert ws.scope(first, request | {"operation": "scan"})["reason"] == "operation_out_of_scope"
    with patch("app.conversation.security_workspaces.datetime", wraps=datetime) as clock:
        clock.now.return_value = datetime(2099, 1, 1, tzinfo=timezone.utc)
        assert ws.scope(first, request)["reason"] == "authorization_expired"
    ws.add(first, "revocation", {"target": target, "reason": "Permission withdrawn"})
    with pytest.raises(Problem, match="authorization_required"):
        ws.add(first, "plan", plan)
    assert [row["kind"] for row in ws.history(first)] == ["target", "authorization", "plan", "revocation"]
    assert ws.history(second) == []


def test_owner_api_and_isolated_context(tmp_path):
    class Provider:
        name = model = "fixture"
        demo = configured = True
        timeout = 2

    path = tmp_path / "chat.sqlite"
    password = "synthetic workspace fixture only"
    initialize(auth_path(path), password)
    server = make_server(path, Provider(), port=0)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    port = server.server_port
    headers = {"Origin": f"http://127.0.0.1:{port}", "X-MY-Agent": "1",
               "Content-Type": "application/json"}

    def send(method, resource, body=None):
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=4)) as conn:
            conn.request(method, "/api/v1/" + resource, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read()), response.headers

    try:
        assert send("GET", "workspaces")[0] == 401
        status, _, login = send("POST", "auth/login", {"password": password})
        assert status == 200
        headers["Cookie"] = login["Set-Cookie"].split(";", 1)[0]
        status, project, _ = send("POST", "workspaces", {"name": "Fixture", "kind": "bug_bounty"})
        assert status == 201
        root = "workspaces/" + project["id"]
        _, second, _ = send("POST", "workspaces", {"name": "Separate", "kind": "pentest"})
        other = "workspaces/" + second["id"]
        assert send("POST", root + "/target", {"host": "*.example.org"})[0] == 400
        _, target, _ = send("POST", root + "/target", {"host": "example.org"})
        assert send("POST", root + "/target", {"host": "EXAMPLE.ORG"})[0] == 409
        _, finding, _ = send("POST", root + "/finding", {
            "target": target["id"], "title": "Fixture", "description": "Observed in supplied report",
        })
        evidence = {"finding": finding["id"], "name": "Fixture", "text": "Example text"}
        assert send("POST", other + "/evidence", evidence)[0] == 404
        status, item, _ = send("POST", root + "/evidence", evidence)
        assert status == 201
        assert item["data"]["sha256"] == hashlib.sha256(b"Example text").hexdigest()
        assert send("GET", other + "/records/" + item["id"])[0] == 404
        assert send("GET", root + "/history?after=" + str(finding["seq"]))[1][0]["id"] == item["id"]
        assert send("POST", root + "/context", {"text": "Project-only notes"})[0] == 201
        engine = server.engine
        engine.memory.save("project", project["id"], "notes", "Private notes",
                           confirmed=True)
        with pytest.raises(ValueError, match="cannot be shared"):
            engine.memory.save("project", project["id"], "notes", "Private notes",
                               confirmed=True, share=True)
        assert not engine.memory.context(f"@project:{project['id']} notes", [], 3, 1200)
        engine.knowledge.ingest_upload("private.txt", b"Private notes", approve=True, share=False)
        engine.knowledge.ingest_upload("shared.txt", b"Shared notes", approve=True, share=True)
        query = {"query": "notes", "include_shared_knowledge": False}
        _, result, _ = send("POST", root + "/context/resolve", query)
        assert result["notes"][0]["data"]["text"] == "Project-only notes"
        assert result["memory"][0]["content"] == "Private notes"
        assert result["knowledge"] == []
        _, isolated, _ = send("POST", other + "/context/resolve", query | {"include_shared_knowledge": True})
        assert isolated["memory"] == isolated["notes"] == []
        assert [row["body"] for row in isolated["knowledge"]] == ["Shared notes"]
        endpoint = root + "/findings/" + finding["id"]
        assessment = root + "/targets/" + target["id"] + "/assessment"
        assert send("POST", assessment, {})[0] == 403
        assert send("GET", endpoint + "/report")[0] == 403
        assert send("POST", root + "/authorization", grant(target["id"], operations=["evidence_review"]))[0] == 201
        status, report, _ = send("GET", endpoint + "/report")
        assert status == 200 and report["observations"][0]["id"] == item["id"]
        assert send("POST", assessment, {})[0] == 403  # Evidence-only grant.
        assert send("GET", other + "/findings/" + finding["id"] + "/report")[0] == 404
        status, refs, _ = send("POST", endpoint + "/references", {})
        assert status == 200 and set(refs) == {"memory", "knowledge", "notes", "intelligence"}
        status, reviewed, _ = send("POST", endpoint + "/review", {
            "snapshot": report["snapshot"], "approve": True, "outcome": "verified",
            "reason": "Reviewed fixture", "cvss_score": None, "cvss_version": None})
        assert status == 201 and reviewed["status"] == "verified"
        body = {"finding": finding["id"], "goal": "review_evidence"}
        assert send("POST", root + "/tasks", body)[0] == 403
        assert send("POST", root + "/authorization", grant(target["id"], operations=[
            "assessment_plan", "evidence_review"]))[0] == 201
        status, progress, _ = send("POST", assessment, {"query": "Review API security"})
        assert status == 200 and progress["advisory_only"]
        assert progress["methodology"]["specialization"] == "api-security-review"
        assert progress["findings"][0]["owner_decision"] is None
        assert "stale_decision" in progress["findings"][0]["gaps"] and "background" not in progress
        assert send("POST", other + "/targets/" + target["id"] + "/assessment", {})[0] == 404
        assert send("GET", assessment)[0] == 404
        saved_cookie = headers.pop("Cookie")
        assert send("POST", assessment, {})[0] == 401
        report_root = root + "/targets/" + target["id"] + "/report"
        assert send("POST", report_root + "/draft", {})[0] == 401
        headers["Cookie"] = saved_cookie
        status, draft, _ = send("POST", report_root + "/draft", {})
        assert status == 200 and draft["report"]["template"] == "bug_bounty"
        assert send("POST", report_root + "/finalize", {"snapshot": draft["snapshot"], "approve": False})[0] == 400
        status, exported, _ = send("POST", report_root + "/finalize", {
            "snapshot": draft["snapshot"], "approve": True,
        })
        assert status == 200 and exported["approval"]["id"]
        assert exported["report"] == draft["report"]
        _, lesson_source, _ = send("POST", root + "/finding", {
            "target": target["id"], "title": "Lesson source", "description": "Defensive fixture",
        })
        source_id = lesson_source["id"]
        assert send("POST", root + "/evidence", evidence | {"finding": source_id})[0] == 201
        lesson_endpoint = root + "/findings/" + source_id
        route = lesson_endpoint + "/lessons"
        status, snapshot, _ = send("GET", lesson_endpoint + "/report")
        assert status == 200
        lesson_body = {"snapshot": snapshot["snapshot"], "reason": "Owner learning review",
                "expires": FUTURE, "title": "Evidence retention", "guidance": "Link evidence to session controls.",
                "skill": "authentication-review", "base_version": 0, "approve": True}
        assert send("POST", route, lesson_body)[0] == 409  # Receipt does not verify a finding.
        assert send("POST", lesson_endpoint + "/review", {
            "snapshot": snapshot["snapshot"], "approve": True, "outcome": "verified",
            "reason": "Reviewed under new authorization", "cvss_score": None, "cvss_version": None,
        })[0] == 201
        status, lesson, _ = send("POST", route, lesson_body)
        assert status == 201 and lesson["data"]["version"] == 1
        assert send("GET", route)[1][0]["id"] == lesson["id"]
        assert send("GET", route + "?after=" + str(lesson["seq"]))[1] == []
        assert send("GET", other + "/findings/" + source_id + "/lessons")[0] == 404
        status, context, _ = send("POST", assessment, {
            "query": "Review authentication: session controls", "include_lessons": True,
        })
        assert status == 200 and context["lessons"]["items"][0]["id"] == lesson["id"]

        status, task, _ = send("POST", root + "/tasks", body)
        assert status == 201
        task_path = root + "/tasks/" + task["id"]
        assert send("GET", endpoint + "/tasks")[1][0]["id"] == task["id"]
        assert send("GET", other + "/findings/" + finding["id"] + "/tasks")[0] == 404
        assert send("GET", other + "/tasks/" + task["id"])[0] == 404
        assert send("POST", task_path + "/approve", {"approve": True})[0] == 200
        status, run, _ = send("POST", task_path + "/automate", {"approve": True, "steps": ["inspect_evidence"]})
        assert status == 200 and run["steps"][0]["mode"] == "workflow"
        assert run["state"] == "paused" and run["checkpoint_reason"] == "owner_review_required"
        assert send("POST", task_path + "/resume", {"approve": True, "generation": run["generation"]})[0] == 200
        status, paused, _ = send("POST", task_path + "/pause", {"generation": run["generation"]})
        assert status == 200 and paused["state"] == "paused"
        assert send("POST", task_path + "/resume", {"approve": True, "generation": paused["generation"]})[0] == 200
        assert send("POST", task_path + "/cancel", {})[0] == 200
        assert send("GET", task_path)[1]["state"] == "cancelled"

    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_context_resolves_only_local_evidence_and_public_opt_in(tmp_path, monkeypatch):
    from app.conversation.knowledge import Knowledge
    from app.conversation.memory import Memory

    store = Store(tmp_path / "db")
    ws = Workspaces(store)
    memory, knowledge = Memory(store.tx), Knowledge(store.tx)
    first = ws.create({"kind": "pentest", "name": "First"})["id"]
    second = ws.create({"kind": "bug_bounty", "name": "Second"})["id"]
    ws.add(first, "context", {"text": "Orchid patch review."})
    ws.add(first, "context", {"text": "Later unrelated note."})
    for project, body in [(first, "Orchid observation. " + "অনুলিপি " * 400),
                          (second, "Orchid confidential investigation.")]:
        target = ws.add(project, "target", {"host": "example.org"})
        finding = ws.add(project, "finding", {"target": target["id"], "title": "Finding",
                                             "description": "Fixture description"})
        item = ws.add(project, "evidence", {"finding": finding["id"], "name": "Notes", "text": body})
        if project == first:
            original = item
    cached = [{"name": "NVD", "document": "nvd:fixture", "body": "Public advisory summary."}]
    monkeypatch.setattr("app.conversation.security_workspaces.cached_evidence", lambda *_: cached)
    base = {"query": "Orchid", "include_shared_knowledge": False}
    assert "evidence" not in ws.context(first, base, memory, knowledge)
    response = ws.context(first, base | {"include_evidence": True, "include_public_intelligence": True},
                          memory, knowledge)
    assert response["notes"][0]["data"]["text"] == "Orchid patch review."
    excerpt, = response["evidence"]
    assert excerpt["id"] == original["id"] and excerpt["parent"] == original["parent"]
    assert excerpt["data"]["sha256"] == original["data"]["sha256"]
    assert excerpt["data"]["text"] == original["data"]["text"][excerpt["excerpt_start"]:excerpt["excerpt_end"]]
    assert response["intelligence"][0]["citation"] == "K1"
    assert "confidential" not in json.dumps(response)
    assert len(json.dumps(response, ensure_ascii=False).encode()) <= 12000
    with pytest.raises(Problem, match="invalid_workspace_record"):
        ws.context(first, base | {"include_evidence": 1}, memory, knowledge)


def test_evidence_snapshot_review_and_integrity(tmp_path):
    ws = Workspaces(Store(tmp_path / "workspace.sqlite"))
    project = ws.create({"kind": "pentest", "name": "Fixture"})["id"]
    target = ws.add(project, "target", {"host": "fixture.example"})["id"]
    def finding(title):
        return ws.add(project, "finding", dict(target=target, title=title, description="Possible exposure"))["id"]
    first, second = finding("First"), finding("Second")
    def attach(parent):
        return ws.add(project, "evidence", dict(finding=parent, name="Log", source="fixture",
                                                text="Observed password=synthetic"))
    evidence = attach(first)
    assert "synthetic" not in evidence["data"]["text"]
    attach(first)
    match = attach(second)
    with pytest.raises(Problem, match="authorization_required"):
        ws.assessment(project, first)
    ws.add(project, "authorization", grant(target, operations=["evidence_review"]))
    report = ws.assessment(project, first)
    assert report["status"] == "unreviewed" and report["complete"]
    assert report["observations"][1]["duplicate_of"]
    assert report["related"][0]["evidence"] == match["id"]
    decision = dict(snapshot=report["snapshot"], outcome="verified", reason="Reviewed supplied log",
                    approve=True, cvss_version="3.1", cvss_score=7.5)
    with pytest.raises(Problem, match="invalid_review"):
        ws.assessment(project, first, decision | {"approve": False})
    assert ws.assessment(project, first, decision)["review"]["risk"]["severity"] == "high"
    assert ws.assessment(project, first, decision | {"outcome": "false_positive"})["status"] == "false_positive"
    attach(first)
    with pytest.raises(Problem, match="evidence_review_required"):
        ws.assessment(project, first, decision)
    with ws.store.tx() as db:
        db.execute("UPDATE security_records SET data=json_set(data,'$.text','changed') WHERE id=?", (evidence["id"],))
    result = ws.assessment(project, first)
    assert result["integrity_failures"] == [evidence["id"]] and result["status"] == "unreviewed"
    with pytest.raises(Problem, match="evidence_review_required"):
        ws.assessment(project, first, decision | {"snapshot": result["snapshot"]})
    ws.add(project, "revocation", dict(target=target, reason="Closed"))
    with pytest.raises(Problem, match="authorization_required"):
        ws.assessment(project, first)
