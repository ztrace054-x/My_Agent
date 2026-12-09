from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.store import Problem, Store
from app.conversation.task_planner import TaskPlanner


@pytest.fixture
def setup(tmp_path):
    store = Store(tmp_path / "local.sqlite")
    planner = TaskPlanner(store, Memory(store.tx), Knowledge(store.tx))
    ws = planner.ws
    project = ws.create(dict(kind="pentest", name="Fixture"))["id"]
    target = ws.add(project, "target", dict(host="fixture.example"))["id"]
    ws.add(project, "authorization", dict(target=target, written_permission="Fixture",
           rules_of_engagement="Document review", expires="2099-01-01T00:00:00Z",
           operations=["assessment_plan", "evidence_review"], approve=True))
    finding = ws.add(project, "finding", dict(target=target, title="Fixture", description="Fixture review"))["id"]
    evidence = ws.add(project, "evidence", dict(finding=finding, name="Sample", text="Synthetic observation"))
    return planner, project, finding, evidence


@pytest.mark.parametrize("goal", ["review_evidence", "research_remediation"])
def test_owner_steps(setup, goal):
    planner, project, finding, evidence = setup
    plan = planner.create(project, dict(goal=goal, finding=finding))
    def act(action, **body):
        return planner.action(project, plan["id"], action, body)
    with pytest.raises(Problem, match="not_found"):
        planner.action("other", plan["id"], "status", {})
    with pytest.raises(Problem, match="task_state_conflict"):
        act("advance", step="inspect_evidence")
    with pytest.raises(Problem, match="invalid_task_action"):
        act("approve", approve=1)
    act("approve", approve=True)
    with pytest.raises(Problem, match="task_state_conflict"):
        act("advance", step="synthesize")
    for step in plan["steps"]:
        result = act("advance", step=step["capability"])
    assert result["state"] == "completed"
    assert result["result"]["observations"][0]["id"] == evidence["id"]
    assert result["result"]["status"] == "unreviewed"
    assert bool(result["result"]["background"]) == (goal == "research_remediation")
    planner.ws.add(project, "revocation", dict(target=plan["target"], reason="Closed"))
    with pytest.raises(Problem, match="authorization_required"):
        act("status")


def test_cancel_during_read(setup, monkeypatch):
    planner, project, finding, _ = setup
    ident = planner.create(project, dict(goal="review_evidence", finding=finding))["id"]
    planner.action(project, ident, "approve", {"approve": True})
    started, release = Event(), Event()
    def slow(*args):
        started.set()
        assert release.wait(3)
        return {}
    monkeypatch.setattr(planner, "_execute", slow)
    with ThreadPoolExecutor() as pool:
        worker = pool.submit(planner.action, project, ident, "advance", {"step": "inspect_evidence"})
        assert started.wait(3)
        planner.action(project, ident, "cancel", {})
        release.set()
        with pytest.raises(Problem, match="task_stopped"):
            worker.result()
    assert planner.action(project, ident, "status", {})["state"] == "cancelled"


def test_budget_failure_is_terminal(setup, monkeypatch):
    planner, project, finding, _ = setup
    ident = planner.create(project, dict(goal="review_evidence", finding=finding))["id"]
    planner.action(project, ident, "approve", {"approve": True})
    monkeypatch.setattr("app.conversation.task_planner.MAX_BYTES", 1)
    with pytest.raises(Problem, match="task_output_budget"):
        planner.action(project, ident, "advance", {"step": "inspect_evidence"})
    state = planner.action(project, ident, "status", {})
    assert [s["state"] for s in state["steps"]] == ["failed", "skipped"]
    assert state["result"] is None


def restart(planner):
    store = Store(planner.ws.store.path)
    return TaskPlanner(store, Memory(store.tx), Knowledge(store.tx))


def test_restart_resumes_from_checkpoint_with_fresh_approval(setup):
    planner, project, finding, evidence = setup
    ident = planner.create(project, dict(goal="research_remediation", finding=finding))["id"]
    planner.action(project, ident, "approve", {"approve": True})
    checkpoint = planner.action(project, ident, "advance", {"step": "inspect_evidence"})
    service = restart(planner)
    task, = service.list_for_finding(project, finding)
    assert task["state"] == "interrupted" and task["attempts"] == 1
    assert task["steps"][0]["state"] == "completed"
    assert task["output_bytes"] == checkpoint["output_bytes"] > 0
    with pytest.raises(Problem, match="task_state_conflict"):
        service.action(project, ident, "approve", {"approve": True})
    stale_generation = task["generation"]
    service = restart(service)
    with pytest.raises(Problem, match="task_state_conflict"):
        service.action(project, ident, "resume", {"approve": True, "generation": stale_generation})
    token = {"generation": service.action(project, ident, "status", {})["generation"]}
    service.action(project, ident, "resume", {"approve": True, **token})
    with pytest.raises(Problem, match="task_state_conflict"):
        service.action(project, ident, "advance", {"step": "retrieve_references"})
    for step in ("retrieve_references", "synthesize"):
        result = service.action(project, ident, "advance", {"step": step, **token})
    assert result["attempts"] == result["step_budget"] == 3
    assert result["result"]["observations"][0]["id"] == evidence["id"]
    assert restart(service).action(project, ident, "status", {}) == result
    other = service.ws.create(dict(kind="pentest", name="Separate"))["id"]
    with pytest.raises(Problem, match="not_found"):
        service.list_for_finding(other, finding)


def test_restart_fences_inflight_step_and_rejects_duplicate(setup, monkeypatch):
    planner, project, finding, _ = setup
    ident = planner.create(project, dict(goal="review_evidence", finding=finding))["id"]
    planner.action(project, ident, "approve", {"approve": True})
    started, release = Event(), Event()
    def slow(*args):
        started.set()
        assert release.wait(4)
        return {}
    monkeypatch.setattr(planner, "_execute", slow)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(planner.action, project, ident, "advance", {"step": "inspect_evidence"})
        assert started.wait(3)
        with pytest.raises(Problem, match="task_state_conflict"):
            planner.action(project, ident, "advance", {"step": "inspect_evidence"})
        service = restart(planner)
        release.set()
        with pytest.raises(Problem, match="task_stopped"):
            future.result()
    status = service.action(project, ident, "status", {})
    assert status["error"] == "task_step_outcome_unknown" and status["attempts"] == 1
    assert status["result"] is None and status["state"] == "failed"


def test_expiry_and_changed_scope_after_restart(setup, monkeypatch):
    planner, project, finding, _ = setup
    plan = planner.create(project, dict(goal="review_evidence", finding=finding))
    service = restart(planner)
    interrupted = service.action(project, plan["id"], "status", {})
    service.ws.add(project, "authorization", dict(target=plan["target"], written_permission="Replacement",
           rules_of_engagement="Local review", expires="2099-01-01T00:00:00Z",
           operations=["assessment_plan", "evidence_review"], approve=True))
    with pytest.raises(Problem, match="task_authorization_changed"):
        service.action(project, plan["id"], "resume", {"approve": True, "generation": interrupted["generation"]})
    plan = service.create(project, dict(goal="review_evidence", finding=finding))
    monkeypatch.setattr("app.conversation.task_planner.time", lambda: plan["expires"] + 1)
    assert service.action(project, plan["id"], "status", {})["state"] == "expired"
    with pytest.raises(Problem, match="task_state_conflict"):
        service.action(project, plan["id"], "approve", {"approve": True})


def test_task_backup_restore_retains_checkpoint(setup, tmp_path):
    from app.conversation import backup
    from app.conversation.auth import auth_path, initialize
    planner, project, finding, _ = setup
    ident = planner.create(project, dict(goal="review_evidence", finding=finding))["id"]
    planner.action(project, ident, "approve", {"approve": True})
    planner.action(project, ident, "advance", {"step": "inspect_evidence"})
    database = planner.ws.store.path
    database.chmod(0o600)
    initialize(auth_path(database), "synthetic task backup password")
    archive = tmp_path / "archive"
    backup.create(database, archive)
    restored = backup.restore(archive, tmp_path / "restored")
    store = Store(restored["conversation_database"])
    service = TaskPlanner(store, Memory(store.tx), Knowledge(store.tx))
    status = service.action(project, ident, "status", {})
    assert status["state"] == "interrupted"
    token = {"generation": status["generation"]}
    service.action(project, ident, "resume", {"approve": True, **token})
    assert service.action(project, ident, "advance", {"step": "synthesize", **token})["state"] == "completed"


@pytest.mark.parametrize("verified", [True, False])
def test_approved_workflow_and_synthesis_checkpoint(setup, verified):
    planner, project, finding, _ = setup
    if verified:
        snapshot = planner.ws.assessment(project, finding)["snapshot"]
        planner.ws.assessment(project, finding, dict(snapshot=snapshot, approve=True, outcome="verified",
                              reason="Reviewed fixture", cvss_score=None, cvss_version=None))
    task = planner.create(project, dict(goal="research_remediation", finding=finding))
    def act(action, **body):
        return planner.action(project, task["id"], action, body)
    act("approve", approve=True)
    with pytest.raises(Problem):
        act("automate", approve=True, steps=["synthesize"])
    reads = ["inspect_evidence", "retrieve_references"]
    plan = act("automate", approve=True, steps=reads)
    assert plan["steps"][0]["approval"]["steps"] == reads
    if verified:
        assert plan["state"] == "ready" and plan["attempts"] == 2
        assert plan["steps"][1]["approval"] == plan["steps"][0]["approval"]
        final = act("advance", step="synthesize")
        assert final["steps"][-1]["snapshot"] == final["result"]["snapshot"]
    else:
        assert plan["state"] == "paused" and plan["attempts"] == 1
        act("resume", approve=True, generation=plan["generation"])
        with pytest.raises(Problem, match="task_review_required"):
            act("automate", approve=True, steps=reads[1:], generation=plan["generation"])


def test_pause_fences_prior_workflow_approval(setup):
    planner, project, finding, _ = setup
    ident = planner.create(project, dict(goal="review_evidence", finding=finding))["id"]
    planner.action(project, ident, "approve", {"approve": True})
    paused = planner.action(project, ident, "pause", {})
    planner.action(project, ident, "resume", {"approve": True, "generation": paused["generation"]})
    with pytest.raises(Problem):
        planner.action(project, ident, "automate", {"approve": True, "steps": ["inspect_evidence"]})


def test_revocation_between_automatic_steps_stops_dispatch(setup, monkeypatch):
    planner, project, finding, _ = setup
    report = planner.ws.assessment(project, finding)
    planner.ws.assessment(project, finding, dict(snapshot=report["snapshot"], approve=True,
                          outcome="verified", reason="Reviewed", cvss_score=None, cvss_version=None))
    task = planner.create(project, dict(goal="research_remediation", finding=finding))
    planner.action(project, task["id"], "approve", {"approve": True})
    original = planner._action
    def revoke_after_checkpoint(*args):
        result = original(*args)
        if args[2] == "advance" and result["attempts"] == 1:
            planner.ws.add(project, "revocation", dict(target=task["target"], reason="Closed"))
        return result
    monkeypatch.setattr(planner, "_action", revoke_after_checkpoint)
    with pytest.raises(Problem, match="authorization_required"):
        planner.action(project, task["id"], "automate", dict(approve=True, steps=[
            "inspect_evidence", "retrieve_references"]))
    with planner.ws.store.tx(write=False) as db:
        attempts, = db.execute("SELECT json_extract(plan,'$.attempts') FROM agent_tasks WHERE id=?",
                               (task["id"],)).fetchone()
    assert attempts == 1


def test_pause_during_automated_read_preserves_checkpoint(setup, monkeypatch):
    planner, project, finding, _ = setup
    report = planner.ws.assessment(project, finding)
    planner.ws.assessment(project, finding, dict(snapshot=report["snapshot"], approve=True, outcome="verified",
                          reason="Reviewed fixture", cvss_score=None, cvss_version=None))
    task = planner.create(project, dict(goal="research_remediation", finding=finding))
    ident = task["id"]
    planner.action(project, ident, "approve", {"approve": True})
    original = planner._execute
    started, release = Event(), Event()
    def delayed(*args):
        started.set()
        assert release.wait(3)
        return original(*args)
    monkeypatch.setattr(planner, "_execute", delayed)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(planner.action, project, ident, "automate",
                             {"approve": True, "steps": ["inspect_evidence", "retrieve_references"]})
        assert started.wait(3)
        assert planner.action(project, ident, "pause", {})["pause_requested"]
        release.set()
        plan = future.result()
    assert plan["state"] == "paused" and plan["attempts"] == 1
    assert plan["steps"][1]["state"] == "pending"
    restored = restart(planner).action(project, ident, "status", {})
    assert restored["state"] == "interrupted" and restored["generation"] != plan["generation"]


def test_owner_reference_step_rejects_a_stale_review_before_retrieval(setup, monkeypatch):
    planner, project, finding, _ = setup
    ident = planner.create(project, {"goal": "research_remediation", "finding": finding})["id"]
    planner.action(project, ident, "approve", {"approve": True})
    inspected = planner.action(project, ident, "advance", {"step": "inspect_evidence"})
    snapshot = inspected["steps"][0]["snapshot"]
    planner.ws.assessment(project, finding, {"snapshot": snapshot, "outcome": "verified",
        "reason": "Owner checked the fixture", "approve": True, "cvss_score": None, "cvss_version": None})
    assert planner.ws.assessment(project, finding)["snapshot"] == snapshot
    loaded = []
    monkeypatch.setattr(planner.ws, "references", lambda *_: loaded.append(True) or {})
    with pytest.raises(Problem, match="task_evidence_changed"):
        planner.action(project, ident, "advance", {"step": "retrieve_references"})
    assert not loaded
    state = planner.action(project, ident, "status", {})
    assert state["state"] == "failed"
    assert state["result"] is None
