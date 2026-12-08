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
