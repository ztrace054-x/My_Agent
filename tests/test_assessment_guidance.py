from datetime import date
import json

import pytest

from app.conversation import knowledge_packs, vulnerability_intelligence as intel
from app.conversation.assessment_guidance import FINDING_LIMIT
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Problem
from test_reasoning import service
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
