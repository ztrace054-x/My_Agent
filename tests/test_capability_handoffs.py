"""Independent offline checks for reviewed-evidence and reference handoffs."""
import json

import pytest

from app.conversation import vulnerability_intelligence as intel
from app.conversation.store import Problem
from test_task_planner import setup  # noqa: F401 (pytest fixture)
from test_vulnerability_intelligence import CVE, KEV

TEXT = b"Fixture review procedure: confirm the maintenance window."
REFERENCE_KEYS = {"memory", "knowledge", "notes", "intelligence"}


def checkpoint(planner, project, finding, *, references=True):
    goal = "research_remediation" if references else "review_evidence"
    plan = planner.create(project, {"goal": goal, "finding": finding})
    ident = plan["id"]

    def act(action, **body):
        return planner.action(project, ident, action, body)

    act("approve", approve=True)
    act("advance", step="inspect_evidence")
    if references:
        act("advance", step="retrieve_references")
    return act


def rejected(act, code):
    with pytest.raises(Problem, match=f"^{code}$"):
        act("advance", step="synthesize")
    plan = act("status")
    assert plan["state"] == "failed" and plan["result"] is None
    assert plan["error"] == code
    assert plan["attempts"] == plan["step_budget"]


def test_current_synthesis_retains_exact_reference_provenance(setup):
    planner, project, finding, evidence = setup
    wk = planner.knowledge
    document = wk.ingest_upload("review.txt", TEXT, approve=True, share=True)
    memo = planner.memory.save("project", project, "review", "Fixture review keeps a record.",
                               confirmed=True)
    note = planner.ws.add(project, "context", {"text": "Fixture review follows the maintenance window."})
    planner.knowledge.ingest_upload("private.txt", b"Fixture review PRIVATE-DISTRACTOR",
                                    approve=True, share=False)
    other = planner.ws.create({"kind": "pentest", "name": "Other workspace"})["id"]
    planner.memory.save("project", other, "review", "Fixture review FOREIGN-DISTRACTOR", confirmed=True)

    act = checkpoint(planner, project, finding)
    result = act("advance", step="synthesize")["result"]
    assert (result["status"], result["observations"][0]["id"]) == ("unreviewed", evidence["id"])
    bg = result["background"]
    assert set(bg) == REFERENCE_KEYS
    kd, = bg["knowledge"]
    mem, = bg["memory"]
    n, = bg["notes"]
    assert kd["document"] == document and kd["chunk_id"] and kd["name"] == "review.txt"
    assert mem["source"] == memo and mem["version"] == 1
    assert n["source"] == note["id"] and n["created"] == note["created"]
    serialized = json.dumps(result)
    assert "PRIVATE-DISTRACTOR" not in serialized and "FOREIGN-DISTRACTOR" not in serialized


@pytest.mark.parametrize("mutation", ["deleted_document", "same_bytes_new_document", "corrected_memory"])
def test_synthesis_does_not_publish_superseded_reference(setup, mutation):
    planner, project, finding, _ = setup
    if mutation == "corrected_memory":
        memo = planner.memory.save("project", project, "review", "Fixture review uses the old window.",
                                   confirmed=True)
    else:
        doc = planner.knowledge.ingest_upload("review.txt", TEXT, approve=True, share=True)
    act = checkpoint(planner, project, finding)
    if mutation == "corrected_memory":
        planner.memory.save("project", project, "review", "Fixture review uses the new window.",
                            confirmed=True, ident=memo, version=1, feedback=True)
    else:
        assert planner.knowledge.delete(doc, approve=True)
        if mutation == "same_bytes_new_document":
            assert planner.knowledge.ingest_upload("review.txt", TEXT, approve=True, share=True) != doc
    rejected(act, "task_references_changed")


def test_owner_can_withdraw_pack_sharing_between_capabilities(setup):
    planner, project, initial, _ = setup
    target = planner.ws.get(project, initial)["parent"]
    finding = planner.ws.add(project, "finding", {"target": target, "title": "Sharing fixture",
        "description": "Missing authorization in the fixture access policy."})["id"]
    pack = "server-authorization"
    doc = planner.knowledge.ingest_pack(pack, approve=True, share=True)
    report = planner.ws.assessment(project, finding)
    assert planner.ws.references(project, report, planner.memory, planner.knowledge)["knowledge"]
    act = checkpoint(planner, project, finding)
    assert planner.knowledge.ingest_pack(pack, approve=True, replace=True, share=False) == doc
    assert not planner.ws.references(project, report, planner.memory, planner.knowledge)["knowledge"]
    rejected(act, "task_references_changed")


def test_synthesis_does_not_publish_expired_cache_checkpoint(setup, tmp_path, monkeypatch):
    planner, project, initial, _ = setup
    target = planner.ws.get(project, initial)["parent"]
    finding = planner.ws.add(project, "finding", {"target": target, "title": "Cache fixture",
        "description": f"Review maintenance for {CVE}"})["id"]
    planner.ws.add(project, "evidence", {"finding": finding, "name": "Snapshot", "text": "Fixture evidence"})
    cache = intel.Cache(tmp_path / "cache", create=True)
    monkeypatch.setenv(intel.CACHE_ENV, str(cache.path.parent))
    assert intel.refresh(cache, CVE, ("kev",), download=lambda *_: KEV) == {"kev": "updated"}
    assert intel.cached_evidence(CVE, 2)
    act = checkpoint(planner, project, finding)
    monkeypatch.setattr(intel, "time", lambda: 10**10)
    assert not intel.cached_evidence(CVE, 2)
    rejected(act, "task_references_changed")


def test_evidence_edit_after_synthesis_work_is_fenced_at_publication(setup, monkeypatch):
    planner, project, finding, _ = setup
    act = checkpoint(planner, project, finding, references=False)
    original = planner._execute

    def execute(*args):
        result = original(*args)
        if args[2] == "synthesize":
            planner.ws.add(project, "evidence", {"finding": finding, "name": "New evidence",
                                               "text": "Fixture review has a new observation."})
        return result

    monkeypatch.setattr(planner, "_execute", execute)
    rejected(act, "task_evidence_changed")


def test_review_only_does_not_load_background(setup, monkeypatch):
    planner, project, finding, _ = setup

    def forbidden(*_args, **_kwargs):
        pytest.fail("Review-only workflow tried to load background")

    monkeypatch.setattr(planner.ws, "references", forbidden)
    act = checkpoint(planner, project, finding, references=False)
    assert act("advance", step="synthesize")["result"]["background"] == {}
