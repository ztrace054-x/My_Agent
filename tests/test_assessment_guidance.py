from datetime import date
import json

import pytest

from app.conversation import knowledge_packs, vulnerability_intelligence as intel
from app.conversation.assessment_guidance import FINDING_LIMIT
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Problem
from test_reasoning import service
from test_owner_auth import service as http_service
from test_security_workspaces import grant


@pytest.fixture
def assessment(service):
    engine, provider = service
    ws = Workspaces(engine.store)
    project = ws.create({"kind": "pentest", "name": "Fixture"})["id"]
    target = ws.add(project, "target", {"host": "fixture.example"})["id"]
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))

    def lookup(body=None):
        result = ws.assessment_guidance(project, target, {} if body is None else body,
                                        engine.memory, engine.knowledge)
        assert not provider.prompts
        return result

    def finding(label):
        return ws.add(project, "finding", {"target": target, "title": label, "description": label})["id"]

    return ws, project, target, lookup, finding


def add_evidence(ws, project, finding, text):
    return ws.add(project, "evidence", {"finding": finding, "name": "Synthetic artifact", "text": text})["id"]


def test_coverage_prioritizes_integrity_and_does_not_reuse_stale_decisions(assessment):
    ws, project, target, lookup, finding = assessment
    assert lookup()["coverage"]["status"] == "no_findings"
    plan = ws.add(project, "plan", {"target": target, "title": "Local review", "notes": "Review supplied evidence."})
    done = finding("Owner reviewed fixture")
    add_evidence(ws, project, done, "Approved baseline observation")
    add_evidence(ws, project, done, "Approved baseline observation")
    row = ws.assessment(project, done)
    ws.assessment(project, done, {"snapshot": row["snapshot"], "outcome": "verified", "approve": True,
                                 "reason": "Fixture confirmation", "cvss_score": None, "cvss_version": None})
    complete = lookup()
    assert complete["plan"] == {"id": plan["id"], "current": True}
    assert complete["coverage"]["status"] == "recorded_findings_reviewed"
    assert complete["findings"][0]["distinct_evidence_in_window"] == 1
    assert not complete["recommendations"]

    add_evidence(ws, project, done, "Later approved observation")
    missing = finding("No evidence")
    bad = finding("Integrity fixture")
    evidence = add_evidence(ws, project, bad, "Integrity observation")
    with ws.store.tx() as db:
        db.execute("UPDATE security_records SET data=json_set(data,'$.sha256','bad') WHERE id=?", (evidence,))
    state = lookup({"query": "এপিআই নিরাপত্তা পর্যালোচনা করো"})
    assert state["methodology"]["specialization"] == "api-security-review"
    assert state["coverage"]["status"] == "gaps_remain"
    assert state["coverage"]["owner_decisions_in_window"] == {"none": 3}
    assert [item["finding"] for item in state["recommendations"]] == [bad, missing, done]
    assert [item["code"] for item in state["recommendations"]] == [
        "integrity_failure", "missing_evidence", "stale_decision"]
    assert state["findings"][0]["integrity_failures"] == [evidence]
    assert state["findings"][-1]["snapshot"] == ws.assessment(project, done)["snapshot"]


def test_bounded_windows_cannot_be_reported_as_complete(assessment):
    ws, project, _, lookup, finding = assessment
    for index in range(FINDING_LIMIT + 1):
        last = finding(f"Fixture {index}")
    for index in range(41):
        add_evidence(ws, project, last, f"Archived fixture observation {index}.")
    result = lookup()
    assert result["coverage"]["findings_in_window"] == FINDING_LIMIT
    assert result["coverage"]["finding_window_truncated"]
    assert not result["coverage"]["record_window_complete"]
    assert result["coverage"]["status"] == "partial_window"
    assert result["findings"][0]["distinct_evidence_in_window"] == 40
    assert result["findings"][0]["gaps"] == ["evidence_window_limited"]
    assert len(result["recommendations"]) == 5


def test_routing_and_default_summary_skip_background_reads(assessment, monkeypatch):
    ws, project, target, lookup, _ = assessment
    def not_loaded(*args, **kwargs):
        pytest.fail("unrequested background loaded")
    monkeypatch.setattr(ws, "_background", not_loaded)
    assert "background" not in lookup({"query": "Review authentication"})
    result = lookup({"query": "Review authentication and review access control", "include_background": True})
    assert result["methodology"]["needs_focus"] and "background" not in result
    for body in ([], {"include_background": True}, {"include_background": "true"}, {"other": "flag"}):
        with pytest.raises(Problem, match="invalid_workspace_record"):
            lookup(body)
    ws.add(project, "revocation", {"target": target, "reason": "Fixture grant withdrawn"})
    with pytest.raises(Problem, match="authorization_required"):
        lookup({"query": "Review authentication", "include_background": True})


def test_opt_in_background_remains_local_and_separate(assessment, service, tmp_path, monkeypatch):
    ws, project, target, lookup, finding = assessment
    engine, _ = service
    other = ws.create({"kind": "bug_bounty", "name": "Separate"})["id"]
    ws.add(other, "target", {"host": "fixture.example"})
    second = ws.add(project, "target", {"host": "different.example"})["id"]
    foreign = ws.add(project, "finding", {"target": second, "title": "Unrelated", "description": "Different target"})["id"]
    local = finding("Local authorization finding")
    add_evidence(ws, project, local, "Local evidence excerpt never returned in summary")
    for ident, content in [(project, "Missing authorization policy context"),
                           (other, "Missing authorization foreign workspace marker")]:
        engine.memory.save("project", ident, "authorization", content, confirmed=True)
    engine.knowledge.ingest_upload("private.txt", b"Missing authorization private KB marker",
                                   approve=True, share=False)
    read = knowledge_packs.load
    monkeypatch.setattr(knowledge_packs, "load", lambda ident: read(ident, today=date(2026, 12, 9)))
    engine.knowledge.ingest_pack("server-authorization", approve=True, share=True)
    root = tmp_path / "intel"
    cache = intel.Cache(root, create=True)
    assert intel.refresh(cache, "CWE-862", ("cwe",), download=lambda *_: {"Weaknesses": [
        {"ID": "862", "Name": "Fixture CWE", "Description": "Synthetic classification."}
    ]}) == {"cwe": "updated"}
    monkeypatch.setenv(intel.CACHE_ENV, str(root))
    result = lookup({"query": f"Review access control: missing authorization CWE-862 @project:{other}",
                     "include_background": True})
    assert result["methodology"]["specialization"] == "access-control-review"
    assert result["findings"][0]["finding"] == local and len(result["findings"]) == 1
    assert result["findings"][0]["owner_decision"] is None
    background = result["background"]
    assert background["memory"][0]["content"] == "Missing authorization policy context"
    assert background["knowledge"][0]["name"] == "SORA-reference-server-authorization.md"
    assert background["intelligence"][0]["public_intel"] is True
    payload = json.dumps(result)
    for marker in (foreign, other, "foreign workspace marker", "private KB marker", "evidence excerpt"):
        assert marker not in payload

    original = ws._background
    def revoked(*args, **kwargs):
        response = original(*args, **kwargs)
        ws.add(project, "revocation", {"target": target, "reason": "Revoked during lookup"})
        return response
    monkeypatch.setattr(ws, "_background", revoked)
    with pytest.raises(Problem, match="authorization_required"):
        lookup({"query": "Review access control", "include_background": True})


def test_assessment_reads_without_writing_or_reusing_superseded_plan(assessment):
    from datetime import datetime, timezone
    from unittest.mock import patch

    ws, project, target, lookup, _ = assessment
    plan = ws.add(project, "plan", {"target": target, "title": "Old plan", "notes": "Review supplied evidence."})
    before = ws.history(project)
    assert lookup()["plan"] == {"id": plan["id"], "current": True}
    assert ws.history(project) == before
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))
    state = lookup()
    assert state["plan"] == {"id": plan["id"], "current": False}
    assert state["recommendations"][0]["code"] == "plan_not_current"
    with patch("app.conversation.security_workspaces.datetime", wraps=datetime) as clock:
        clock.now.return_value = datetime(2099, 1, 1, tzinfo=timezone.utc)
        with pytest.raises(Problem, match="authorization_expired"):
            lookup()


def test_owner_http_handoffs_from_import_to_review_report_and_private_lesson(
        tmp_path, monkeypatch, http_service):
    from uuid import uuid4
    from test_artifact_imports import upload
    from test_owner_auth import GeminiFixture, PASSWORD

    monkeypatch.setattr(GeminiFixture, "configured", False)
    server, provider, request = http_service()
    assert request("GET", "ready")[0] == 200
    status, cookie, _ = request("POST", "auth/login", {"password": PASSWORD})
    assert status == 200

    def call(method, path, body=None, status=200):
        code, _, raw = request(method, path, body, cookie)
        assert code == status, (code, raw)
        return json.loads(raw)

    def post(path, body, status=201):
        return call("POST", path, body, status)

    assert call("GET", "provider")["state"] == "NOT CONFIGURED"
    assert request("GET", "kb")[0] == 401
    focus = "Review access control: missing authorization CWE-862"
    project = post("workspaces", {"kind": "pentest", "name": "Local handoff fixture"})["id"]
    root = f"workspaces/{project}"
    target = post(root+"/target", {"host": "fixture.example"})["id"]
    target_url = root+f"/targets/{target}"
    grant_body = grant(target, operations=["assessment_plan", "evidence_review"])
    post(root+"/authorization", grant_body)
    post(root+"/plan", {"target": target, "title": "Review permitted artifacts",
                        "notes": "Local evidence review only."})
    imported = post(root+"/artifacts/import", upload(target, artifact={"version": 1, "findings": [{
        "title": "Fixture access control review", "description": focus,
        "evidence": "Observed fixture access control configuration.",
    }]}))
    manifest = call("GET", root+"/records/"+imported["id"])
    linked, = manifest["data"]["records"]
    finding = linked["finding"]
    evidence = linked["evidence"]
    finding_url = root+f"/findings/{finding}"
    engine = server.engine
    engine.memory.save("project", project, "authorization",
                       "Missing authorization project context", confirmed=True)
    engine.knowledge.ingest_upload("shared.txt", b"Missing authorization shared fixture reference.",
                                   approve=True, share=True)
    rows = post("kb/search", {"query": "Missing authorization"}, 200)
    assert rows[0]["body"] == "Missing authorization shared fixture reference."
    chat = post("conversations", {})["id"]
    message = {"text": "Explain this assessment", "request_id": str(uuid4())}
    endpoint = f"conversations/{chat}/messages"
    assert post(endpoint, message, 403)["error"] == "context_approval_required"
    assert post(endpoint, message | {"approved_context": True, "approved_provider": "Gemini"}, 503)[
        "error"] == "provider_not_configured"
    assert call("GET", f"conversations/{chat}")["messages"] == []
    intel_root = tmp_path / "fixture-advisory"
    cache = intel.Cache(intel_root, create=True)
    assert intel.refresh(cache, "CWE-862", ("cwe",), download=lambda *_: {"Weaknesses": [{
        "ID": "862", "Name": "Fixture CWE", "Description": "Synthetic classification.",
    }]}) == {"cwe": "updated"}
    monkeypatch.setenv(intel.CACHE_ENV, str(intel_root))

    def summary(**options):
        return post(target_url+"/assessment", {"query": focus, **options}, 200)

    def handoff(**options):
        result = summary(**options)
        assert "Observed fixture access control configuration." not in json.dumps(result)
        row, = result["findings"]
        assert row["finding"] == finding
        return row["handoff"]

    assert handoff()["code"] == "review_finding"
    task = post(root+"/tasks", {"goal": "research_remediation", "finding": finding})["id"]
    task_url = root+"/tasks/"+task
    assert handoff()["task"]["id"] == task
    assert handoff()["code"] == "review_task_plan"
    assert post(task_url+"/advance", {"step": "inspect_evidence"}, 409)["error"] == "task_state_conflict"
    post(task_url+"/approve", {"approve": True}, 200)
    assert handoff()["task"]["next_capability"] == "inspect_evidence"
    paused = post(task_url+"/automate", {"approve": True, "steps": ["inspect_evidence"]}, 200)
    preview = handoff()
    assert preview["code"] == "review_checkpoint"
    assert "generation" not in preview["task"] and "result" not in preview["task"]
    assert call("GET", task_url) == paused  # Guidance does not advance the task.
    with monkeypatch.context() as clock:
        clock.setattr("app.conversation.task_planner.time", lambda: paused["expires"] + 1)
        assert handoff()["task"] is None
    assert call("GET", task_url) == paused  # The advisory read did not persist expiration.

    second = post(root+"/target", {"host": "other.example"})["id"]
    post(root+"/authorization", grant(second, operations=["assessment_plan", "evidence_review"]))
    assert post(root+f"/targets/{second}/assessment", {}, 200)["findings"] == []

    observed = call("GET", finding_url+"/report")
    assert observed["observations"][0]["id"] == evidence
    post(finding_url+"/review", {"snapshot": observed["snapshot"], "outcome": "verified",
         "approve": True, "reason": "Owner checked fixture evidence", "cvss_score": None,
         "cvss_version": None})
    changed = handoff()
    assert changed["code"] == "replace_stale_task" and changed["task"]["checkpoint_changed"]
    assert call("GET", finding_url+"/report")["snapshot"] == observed["snapshot"]

    # Even a new resume approval cannot make an old evidence checkpoint current.
    generation = {"generation": paused["generation"]}
    original_refs = engine.planner.ws.references
    references_called = []

    def record_reference(*args, **kwargs):
        references_called.append(True)
        return original_refs(*args, **kwargs)

    monkeypatch.setattr(engine.planner.ws, "references", record_reference)
    error = post(task_url+"/resume", {"approve": True, **generation}, 409)
    assert error["error"] == "task_evidence_changed"
    assert call("GET", task_url) == paused  # No readiness claim or additional attempt.
    assert not references_called
    assert post(task_url+"/cancel", {}, 200)["state"] == "cancelled"

    new_task = post(root+"/tasks", {"goal": "research_remediation", "finding": finding})["id"]
    next_url = root+"/tasks/"+new_task
    post(next_url+"/approve", {"approve": True}, 200)
    for step in ("inspect_evidence", "retrieve_references", "synthesize"):
        completed = post(next_url+"/advance", {"step": step}, 200)
    assert completed["state"] == "completed"
    assert completed["result"]["status"] == "verified"
    assert completed["result"]["observations"][0]["id"] == evidence
    assert set(completed["result"]["background"]) == {"memory", "knowledge", "notes", "intelligence"}
    assert len(references_called) == 2  # One retrieval and one publication-time freshness check.
    assert handoff()["code"] == "draft_or_retain"

    draft = post(target_url+"/report/draft", {}, 200)
    assert draft["approval"] is None
    approved = post(target_url+"/report/finalize", {"snapshot": draft["snapshot"], "approve": True}, 200)
    assert approved["approval"]["id"]
    lesson = post(finding_url+"/lessons", {"base_version": 0, "approve": True,
        "snapshot": observed["snapshot"], "skill": "access-control-review", "title": "Authorization review",
        "guidance": "Record the missing authorization decision.", "reason": "Owner retained a process lesson",
        "expires": "2098-01-01T00:00:00Z"})
    assert "background" not in summary() and "lessons" not in summary()
    full = summary(include_background=True, include_lessons=True)
    assert full["methodology"]["specialization"] == "access-control-review"
    assert full["lessons"]["items"][0]["id"] == lesson["id"]
    assert full["background"]["memory"] and full["background"]["knowledge"]
    assert full["background"]["intelligence"][0]["public_intel"] is True
    assert provider.calls == 0
    assert post(target_url+"/assessment", {"include_lessons": True}, 400)["error"] == "invalid_workspace_record"

    unrelated = post("workspaces", {"kind": "pentest", "name": "Other fixture"})["id"]
    assert post(f"workspaces/{unrelated}/targets/{target}/assessment", {}, 404)["error"] == "not_found"
    post(root+"/revocation", {"target": target, "reason": "Close fixture scope"})
    assert post(target_url+"/assessment", {}, 403)["error"] == "authorization_required"
    post(root+"/authorization", grant_body)
    assert handoff()["task"] is None
    assert summary(include_lessons=True)["lessons"]["items"] == []
