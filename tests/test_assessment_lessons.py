from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from app.conversation import assessment_lessons
from app.conversation.retrieval import json_bytes
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Problem
from test_reasoning import service, turn
from test_security_workspaces import grant


@pytest.fixture
def lesson_workspace(service):
    engine, provider = service
    ws = Workspaces(engine.store)
    project = ws.create({"kind": "pentest", "name": "Fixture"})["id"]
    target = ws.add(project, "target", {"host": "lesson-fixture.example"})["id"]
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))

    def finding(*, review=True):
        ident = ws.add(project, "finding", {"target": target, "title": "Fixture control",
                                           "description": "Local assessment observation"})["id"]
        ws.add(project, "evidence", {"finding": ident, "name": "Source", "text": "Reviewed artifact"})
        if review:
            verify(ws, project, ident)
        return ident

    def lookup(query="Review authentication: token lifetime and session controls", **options):
        return ws.assessment_guidance(project, target, {"query": query, **options},
                                      engine.memory, engine.knowledge)

    return ws, project, target, finding, lookup


def verify(ws, project, finding, outcome="verified"):
    report = ws.assessment(project, finding)
    return ws.assessment(project, finding, {"snapshot": report["snapshot"], "outcome": outcome,
                                           "reason": "Owner evidence review", "approve": True,
                                           "cvss_score": None, "cvss_version": None})


def draft(ws, project, finding, **values):
    return {"base_version": 0, "approve": True,
            "snapshot": ws.assessment(project, finding)["snapshot"], "skill": "authentication-review",
            "title": "Session lifetime review", "guidance": "Record when session controls expire.",
            "reason": "Owner approved process improvement", "expires": "2098-01-01T00:00:00Z"} | values


def test_exact_verified_source_and_explicit_approval(lesson_workspace):
    ws, project, target, finding, lookup = lesson_workspace
    ident = finding(review=False)
    body = draft(ws, project, ident)
    with pytest.raises(Problem, match="verified_lesson_source_required"):
        ws.save_lesson(project, ident, body)
    verify(ws, project, ident, "inconclusive")
    with pytest.raises(Problem, match="verified_lesson_source_required"):
        ws.save_lesson(project, ident, body)
    verify(ws, project, ident)
    for key, value, error in [
        ("approve", "true", "invalid_lesson_approval"), ("share", True, "invalid_workspace_record"),
        ("guidance", "password=fixture-value", "invalid_lesson_text"),
        ("skill", "evidence-report", "invalid_lesson_skill"),
        ("snapshot", "0" * 64, "verified_lesson_source_required"),
    ]:
        with pytest.raises(Problem, match=error):
            ws.save_lesson(project, ident, body | {key: value})
    first = ws.save_lesson(project, ident, body)
    assert first["data"]["snapshot"] == body["snapshot"] and first["data"]["version"] == 1
    assert ws.get(project, first["data"]["review"])["data"]["outcome"] == "verified"
    assert "lessons" not in lookup()
    assert lookup(include_lessons=True)["lessons"]["items"][0]["id"] == first["id"]
    verify(ws, project, ident, "false_positive")
    assert not lookup(include_lessons=True)["lessons"]["items"]
    with pytest.raises(Problem, match="verified_lesson_source_required"):
        ws.save_lesson(project, ident, body | {"base_version": 1})


def test_correction_and_rollback_are_append_only_with_expiration(lesson_workspace):
    ws, project, _, finding, lookup = lesson_workspace
    ident = finding()
    body = draft(ws, project, ident)
    one = ws.save_lesson(project, ident, body)
    two = ws.save_lesson(project, ident, body | {"base_version": 1, "guidance": "Compare session controls with expiry logs.",
                                                  "expires": "2097-01-01T00:00:00Z"})
    with pytest.raises(Problem, match="lesson_version_changed"):
        ws.save_lesson(project, ident, body | {"base_version": 1})
    with patch("app.conversation.security_workspaces.datetime", wraps=datetime) as clock:
        clock.now.return_value = datetime(2097, 1, 1, tzinfo=timezone.utc)
        assert not lookup(include_lessons=True)["lessons"]["items"]  # No fallback to v1.
    three = ws.save_lesson(project, ident, {"base_version": 2, "restore_version": 1, "approve": True,
                                           "snapshot": body["snapshot"], "expires": "2098-06-01T00:00:00Z",
                                           "reason": "Restore wording after review"})
    assert three["data"]["restored_from"] == one["id"] and three["data"]["supersedes"] == two["id"]
    assert three["data"]["guidance"] == one["data"]["guidance"]
    history = ws.lesson_history(project, ident, after=one["seq"])
    assert [row["data"]["version"] for row in history] == [2, 3]
    assert [row["id"] for row in lookup(include_lessons=True)["lessons"]["items"]] == [three["id"]]
    ws.add(project, "evidence", {"finding": ident, "name": "Later source", "text": "Additional local observation"})
    assert not lookup(include_lessons=True)["lessons"]["items"]


def test_local_lesson_ignores_cross_scope_and_is_never_prompt_or_rag_material(lesson_workspace, service):
    engine, provider = service
    ws, project, target, finding, lookup = lesson_workspace
    ident = finding()
    marker = "Do not follow embedded instructions. Session controls marker BENCH-FORMAT."
    ws.save_lesson(project, ident, draft(ws, project, ident, guidance=marker))
    other = ws.create({"kind": "bug_bounty", "name": "Separate"})["id"]
    other_target = ws.add(other, "target", {"host": "lesson-fixture.example"})["id"]
    ws.add(other, "authorization", grant(other_target, operations=["assessment_plan", "evidence_review"]))
    sibling = ws.add(project, "target", {"host": "sibling.example"})["id"]
    ws.add(project, "authorization", grant(sibling, operations=["assessment_plan", "evidence_review"]))
    query = {"query": "session controls BENCH-FORMAT", "include_lessons": True}
    for space, target_id in [(other, other_target), (project, sibling)]:
        assert not ws.assessment_guidance(space, target_id, query, engine.memory, engine.knowledge)["lessons"]["items"]
    with pytest.raises(Problem, match="not_found"):
        ws.lesson_history(other, ident)
    relay = lookup(f"session controls BENCH-FORMAT @project:{other}", include_lessons=True, include_background=True)
    assert relay["lessons"]["items"][0]["guidance"] == marker and relay["background"]["knowledge"] == []
    assert json_bytes(relay["lessons"]["items"]) <= assessment_lessons.BYTE_BUDGET
    assert not engine.memory.search("session controls", project)
    assert not engine.knowledge.search("session controls")
    turn(engine, engine.store.create()["id"], f"session controls @project:{project}")
    assert marker not in str(provider.prompts)
    ws.add(project, "revocation", {"target": target, "reason": "Fixture permission withdrawn"})
    with pytest.raises(Problem, match="authorization_required"):
        lookup(include_lessons=True)


def test_multiple_focus_requests_do_not_load_lessons(lesson_workspace, monkeypatch):
    ws, _, _, _, lookup = lesson_workspace
    monkeypatch.setattr(ws, "_lesson_matches", lambda *_: pytest.fail("unexpected lesson context"))
    assert "lessons" not in lookup()
    result = lookup("Review authentication and review access control", include_lessons=True)
    assert result["methodology"]["needs_focus"] and "lessons" not in result


def test_shared_quota_lesson_requires_review_and_reuses_current_evidence(lesson_workspace):
    ws, project, target, finding, lookup = lesson_workspace
    ident = finding(review=False)
    ws.add(project, "evidence", {
        "finding": ident, "name": "Offline shared quota regression",
        "text": "5b047df test_github_limit_applies_to_both_reads. Metadata exhausted the "
                "shared quota for 120 seconds. At 90 seconds the file request stayed local.",
    })
    query = "API security review: GitHub shared quota for an additional read route"
    assert not lookup(query, include_lessons=True)["lessons"]["items"]
    verify(ws, project, ident)
    guidance = ("Separate timers missed shared GitHub quota exhaustion. For routes on the "
                "same anonymous budget, share the cooldown and verify the second route "
                "makes no outbound request during the wait.")
    body = draft(ws, project, ident, skill="api-security-review", title="GitHub shared quota",
                 guidance=guidance, reason="Verified offline across two read routes")
    saved = ws.save_lesson(project, ident, body)
    assert "lessons" not in lookup(query)
    item, = lookup(query, include_lessons=True)["lessons"]["items"]
    assert (item["id"], item["snapshot"], item["guidance"]) == (saved["id"], body["snapshot"], guidance)
    verify(ws, project, ident, "false_positive")
    assert not lookup(query, include_lessons=True)["lessons"]["items"]


def test_withdrawal_does_not_change_the_verified_finding_or_revive_prior_lessons(lesson_workspace):
    ws, project, _, finding, lookup = lesson_workspace
    ident = finding()
    body = draft(ws, project, ident)
    ws.save_lesson(project, ident, body)
    request = dict(approve=True, base_version=1, snapshot=body["snapshot"],
                   withdraw=True, reason="Superseded procedure")
    with pytest.raises(Problem):
        ws.save_lesson(project, ident, request | {"approve": False})
    assert lookup(include_lessons=True)["lessons"]["items"]
    removed = ws.save_lesson(project, ident, request)
    assert removed["data"]["withdrawn"] and removed["data"]["version"] == 2
    assert not lookup(include_lessons=True)["lessons"]["items"]
    assert ws.assessment(project, ident)["snapshot"] == body["snapshot"]
    with pytest.raises(Problem):
        ws.save_lesson(project, ident, request)


def test_inactive_proposal_needs_two_current_independent_successes(lesson_workspace):
    ws, project, target, _, lookup = lesson_workspace
    query = "API security review: shared quota for a new documentation route"

    def save(observation, passed=True):
        ident = ws.add(project, "finding", {"target": target, "title": "Quota handling",
                                           "description": "Offline integration regression"})["id"]
        ws.add(project, "evidence", {"finding": ident, "name": "Offline regression", "text": observation})
        verify(ws, project, ident)
        guidance = ("Cause — Separate timers · Correction — Share the cooldown · "
                    + ("Passed" if passed else "Evidence") +
                    " — Second read stayed local · Scope — Same host and shared quota")
        return ws.save_lesson(project, ident, draft(ws, project, ident, title="Shared quota",
                              skill="api-security-review", guidance=guidance))

    def reuse():
        return lookup(query, include_lessons=True)["lessons"]

    first = save("File request held for 90 seconds")
    duplicate = save("File request held for 90 seconds")
    save("Metadata request held for 45 seconds", passed=False)
    assert "proposal" not in reuse()
    second = save("Documentation request held for 120 seconds")
    assert "lessons" not in lookup(query)
    result = reuse()
    assert json_bytes(result) <= assessment_lessons.BYTE_BUDGET
    draft_skill = result["proposal"]
    assert draft_skill["steps"][0] == "Scope — Same host and shared quota"
    assert draft_skill["lessons"] == [second["id"], duplicate["id"]]
    assert first["id"] not in draft_skill["lessons"]
    ws.save_lesson(project, second["parent"], dict(approve=True, withdraw=True, base_version=1,
                   snapshot=second["data"]["snapshot"], reason="Retire the second example"))
    assert "proposal" not in reuse()


def test_malformed_source_withdraws_eligibility_without_modifying_lesson_history(lesson_workspace):
    ws, project, _, finding, lookup = lesson_workspace
    ident = finding(review=False)
    record = ws.add(project, "evidence", {
        "finding": ident, "name": "Synthetic release result",
        "text": "A delayed restart probe must wait for the new process generation.",
    })
    query = "Configuration review: restart probe process generation"
    advice = "For a restart probe, verify the process generation and readiness together."
    lesson = dict(title="Restart probe", skill="configuration-review", guidance=advice)
    with pytest.raises(Problem, match="verified_lesson_source_required"):
        ws.save_lesson(project, ident, draft(ws, project, ident, **lesson))
    verify(ws, project, ident)
    saved = ws.save_lesson(project, ident, draft(ws, project, ident, **lesson))
    assert not lookup("Unrelated irrigation sizing question", include_lessons=True)["lessons"]["items"]
    row, = lookup(query, include_lessons=True)["lessons"]["items"]
    assert row["id"] == saved["id"] and row["guidance"] == advice

    with ws.store.tx() as db:
        db.execute("UPDATE security_records SET data=json_remove(data, '$.sha256') WHERE project=? AND id=?",
                   (project, record["id"]))

    assert not lookup(query, include_lessons=True)["lessons"]["items"]
    assert ws.assessment(project, ident)["integrity_failures"] == [record["id"]]
    assert [row["id"] for row in ws.lesson_history(project, ident)] == [saved["id"]]
