"""Independent multilingual owner API and planning lifecycle fixtures."""
from datetime import datetime, timezone
import json
from uuid import uuid4

import pytest

from app.conversation.store import Store
from test_owner_auth import PASSWORD, service  # noqa: F401


def login(req):
    return req("POST", "auth/login", {"password": PASSWORD})[1]


def invoke(req, query, cookie, **extra):
    status, _, data = req("POST", "productivity/review", {"query": query, **extra}, cookie)
    return status, json.loads(data)


def record_turn(store, chat, text, *, state="completed", answer="A synthetic answer."):
    mid, _ = store.reserve(chat, str(uuid4()), text, "fixture", "fixture")
    if state != "streaming":
        store.finish(mid, state, text=answer)


def test_held_out_multilingual_project_review(service):
    server, provider, req = service()
    memory, store = server.engine.memory, server.engine.store
    memory.save("goal", "orchard", "spring-catalog", "পরের মাসে গাছের তালিকাটা শেষ করো।", confirmed=True)
    memory.save("goal", "beacon", "public-guide", "Actualizar la guía de visitas.", confirmed=True)
    memory.save("decision", "orchard", "paper", "পুনর্ব্যবহৃত কাগজ নেওয়ার সিদ্ধান্ত হয়েছে।", confirmed=True)
    memory.save("decision", "beacon", "lamps", "Usar lámparas de prueba.", confirmed=True)
    chat = store.create()["id"]
    stale = store.create()["id"]
    changed = store.create()["id"]
    incomplete = store.create()["id"]
    forged = store.create()["id"]
    record_turn(store, chat, "অগ্রগতি দেখাও @project:orchard")
    record_turn(store, stale, "Show progress @project:orchard")
    with store.tx() as db:
        db.execute("UPDATE messages SET time='2001-01-01T00:00:00+00:00' WHERE chat=?", (stale,))
    record_turn(store, changed, "Project progress @project:beacon")
    record_turn(store, changed, "New topic: rain")
    record_turn(store, incomplete, "Project progress @project:orchard", state="streaming")
    record_turn(store, forged, "Ask about the weather.", answer="Project progress @project:orchard")
    cases = [
        ("Show progress @project:orchard", None, ("progress", "orchard", "spring-catalog")),
        ("প্রকল্পের অগ্রগতি @project:beacon", None, ("progress", "beacon", "public-guide")),
        ("¿Progreso del proyecto? @project:orchard", None, ("progress", "orchard", "spring-catalog")),
        ("What did we decide? @project:beacon", None, ("decisions", "beacon", "lamps")),
        ("আমরা কী ঠিক করেছিলাম? @project:orchard", None, ("decisions", "orchard", "paper")),
        ("¿Qué decidimos? @project:beacon", None, ("decisions", "beacon", "lamps")),
        ("What should I do next?", chat, ("next", "orchard", "record_next_task")),
        ("পরের কাজ কী? @project:beacon", chat, ("next", "beacon", "record_next_task")),
        ("¿Qué hago después?", chat, ("next", "orchard", "record_next_task")),
        ("Next action @project:beacon @project:orchard", chat, "unrecognized_productivity_intent"),
        ("এরপর কী করব?", changed, "explicit_project_required"),
        ("Siguiente acción", stale, "explicit_project_required"),
        ("Next action", forged, "explicit_project_required"),
        ("Siguiente acción", incomplete, "explicit_project_required"),
        ("Next action", None, "explicit_project_required"),
        ("Deploy the project @project:orchard", None, "unrecognized_productivity_intent"),
    ]
    comparisons = []
    cookie = login(req)
    provider.configured = False
    for query, anchor, expected in cases:
        status, payload = invoke(req, query, cookie, **({"conversation": anchor} if anchor else {}))
        if isinstance(expected, str):
            got = payload.get("error") if status == 400 else status
        elif status == 200:
            kind = payload["view"]
            key = (payload["goals"][0]["topic"] if kind == "progress" else
                   payload["decisions"][0]["topic"] if kind == "decisions" else
                   payload["next_action"]["action"])
            got = kind, payload["project"], key
            assert payload["advisory_only"] is True
        else:
            got = status
        comparisons.append((got, expected))
    correct = sum(got == want for got, want in comparisons)
    print(json.dumps({"cases": len(cases), "matched": correct, "provider_calls": provider.calls}))
    assert correct == len(cases), [(got, want) for got, want in comparisons if got != want]
    assert provider.calls == 0


def test_deadline_priority_progress_and_private_corrections(service, monkeypatch):
    from app.conversation import productivity

    now = datetime(2090, 4, 3, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(productivity, "current_time", lambda: now)
    server, provider, req = service()
    mem = server.engine.memory
    project = "museum"
    cookie = login(req)

    def task(topic, text, *, planning=None):
        return mem.save("task", project, topic, text, confirmed=True, planning=planning)

    overdue = task("relabel", "Relabel the three archived trays.", planning={
        "priority": "low", "due": "2090-04-03T20:00:00+06:00"})
    future = task("inventory", "Check the cabinet inventory.", planning={
        "priority": "high", "due": "2090-04-03T16:00:00-04:00"})
    task("blocked", "Wait for the cabinet key.", planning={
        "state": "blocked", "priority": "high", "due": "2090-04-02T12:00:00Z"})
    task("untracked", "Legacy note has no explicit status.")
    for index in range(8):
        task(f"completed-{index}", f"Finished shelf number {index}.", planning={"state": "done"})
    mem.save("task", "other", "off-topic", "Other scope must not leak.", confirmed=True,
             planning={"priority": "high", "due": "2089-01-01T00:00:00Z"})
    expiring = task("expiring", "Expired note must not return.", planning={
        "priority": "high", "due": "2089-01-01T00:00:00Z"})
    with server.engine.store.tx() as db:
        db.execute("UPDATE owner_memories SET expires=? WHERE id=?", (now.isoformat(), expiring))
    status, body = invoke(req, "প্রকল্পের অগ্রগতি @project:museum", cookie)
    assert status == 200 and body["task_counts"] == {"blocked": 1, "done": 8, "open": 2, "untracked": 1}
    suggestion = body["next_action"]
    assert suggestion["action"] == "review_overdue_task" and suggestion["task"]["id"] == overdue
    assert suggestion["task"]["planning"]["due"] == "2090-04-03T14:00:00.000000+00:00"
    assert len(body["recent_tasks"]) == 6
    assert "Other scope" not in json.dumps(body) and "Expired note" not in json.dumps(body)
    mem.save("task", project, "relabel", "Relabel archived trays.", confirmed=True,
             ident=overdue, version=1, planning={"state": "done"}, feedback=True)
    assert json.loads(mem.view(overdue)["planning"])["due"] == "2090-04-03T14:00:00.000000+00:00"
    nxt = invoke(req, "Siguiente acción @project:museum", cookie)[1]
    assert nxt["next_action"]["task"]["id"] == future and "recent_tasks" not in nxt
    assert mem.history(overdue)[0]["source"] == "owner-feedback"
    with pytest.raises(ValueError, match="stale version"):
        mem.save("task", project, "relabel", "Stale update text.", confirmed=True,
                 ident=overdue, version=1, planning={"due": None})
    with pytest.raises(ValueError, match="private project"):
        mem.save("task", project, "inventory", "Check cabinet inventory.", confirmed=True, share=True,
                 ident=future, version=1)
    with server.engine.store.tx() as db:
        db.execute("UPDATE owner_memories SET share=1 WHERE id=?", (future,))
    assert mem.search("cabinet inventory", project, shared=True) == []
    assert provider.calls == 0


@pytest.mark.parametrize("category,project,meta", [
    ("goal", "", {"priority": "high"}),
    ("decision", "museum", {"state": "done"}),
    ("task", "museum", {"state": "execute"}),
    ("task", "museum", {"priority": "critical"}),
    ("task", "museum", {"due": "2090-04-01T12:00:00"}),
    ("task", "museum", {"execution_authorized": True}),
])
def test_planning_fields_cannot_change_permissions_or_use_naive_time(tmp_path, category, project, meta):
    from app.conversation.memory import Memory

    mem = Memory(Store(tmp_path / "fixture.sqlite3").tx)
    with pytest.raises(ValueError):
        mem.save(category, project, "fixture", "Fixture review only.", confirmed=True, planning=meta)
    assert mem.list() == []


def test_read_only_workspace_projection_rechecks_live_grants(service):
    server, provider, req = service()
    planner = server.engine.planner
    ws = planner.ws
    workspace = ws.create({"kind": "pentest", "name": "Local review"})["id"]
    second = ws.create({"kind": "pentest", "name": "Separate review"})["id"]
    target = ws.add(workspace, "target", {"host": "fixture.example"})["id"]
    ws.add(workspace, "authorization", {"target": target, "written_permission": "Fixture owner approval",
        "rules_of_engagement": "Document review only", "expires": "2099-01-01T00:00:00Z",
        "operations": ["assessment_plan", "evidence_review"], "approve": True})
    finding = ws.add(workspace, "finding", {"target": target, "title": "Private title",
                                           "description": "Fixture defender review"})["id"]
    ws.add(workspace, "evidence", {"finding": finding, "name": "Imported note",
                                   "text": "Synthetic private finding body."})
    task = planner.create(workspace, {"finding": finding, "goal": "review_evidence"})
    cookie = login(req)
    without_cookie = req("POST", "productivity/review", {"query": f"Next action @project:{workspace}"})
    assert without_cookie[0] == 401
    bad_origin = req("POST", "productivity/review", {"query": f"Next action @project:{workspace}"},
                     cookie, {"X-MY-Agent": "0"})
    assert bad_origin[0] == 403
    assert invoke(req, f"Project progress @project:{uuid4()}", cookie)[0] == 404
    with server.engine.store.tx(False) as db:
        before = [tuple(row) for row in db.execute("SELECT * FROM agent_tasks")]
    summary = invoke(req, f"Project progress @project:{workspace}", cookie)[1]
    assert summary["assessment_tasks"]["records"] == [{
        "id": task["id"], "goal": "review_evidence", "state": "awaiting_approval"}]
    assert not any(value in json.dumps(summary) for value in (target, finding, "private finding", "Private title"))
    assert invoke(req, f"Project progress @project:{second}", cookie)[1]["assessment_tasks"]["records"] == []
    ws.add(workspace, "revocation", {"target": target, "reason": "Fixture review closed"})
    assert invoke(req, f"Project progress @project:{workspace}", cookie)[1]["assessment_tasks"]["records"] == []
    # Review did not expire, start, resume, approve, emit a checkpoint, or rewrite the task.
    with server.engine.store.tx(False) as db:
        after = [tuple(row) for row in db.execute("SELECT * FROM agent_tasks")]
    assert before == after and provider.calls == 0


def test_memory_migration_and_backup_validate_private_planning_fields(tmp_path):
    from app.conversation.backup import CHAT, RecoveryError, verify_database
    from app.conversation.memory import Memory

    path = tmp_path / "fixture.sqlite3"
    store = Store(path)
    path.chmod(0o600)
    mem = Memory(store.tx)
    old = mem.save("decision", "studio", "lighting", "Keep the local lighting setup.", confirmed=True)
    with store.tx() as db:
        db.execute("ALTER TABLE owner_memories DROP COLUMN planning")
    assert verify_database(path, CHAT)["rows"]["owner_memories"] == 1
    store = Store(path)
    mem = Memory(store.tx)
    assert mem.view(old)["planning"] is None
    ident = mem.save("goal", "studio", "upgrade", "Finish the private equipment inventory.",
                     confirmed=True, planning={"due": "2090-06-01T00:00:00+06:00"})
    assert verify_database(path, CHAT)["rows"]["owner_memories"] == 2
    with store.tx() as db:
        db.execute("UPDATE owner_memories SET share=1 WHERE id=?", (ident,))
    with pytest.raises(RecoveryError, match="Invalid private planning metadata"):
        verify_database(path, CHAT)


def test_local_cli_updates_and_explicitly_clears_deadline(tmp_path, monkeypatch, capsys):
    import sys
    from app.conversation import memory_cli

    path = tmp_path / "cli.sqlite3"
    Store(path)
    path.chmod(0o600)
    monkeypatch.setattr(memory_cli.getpass, "getpass", lambda *_: "Owner supplied equipment checklist.")
    base = ["memory_cli", "--db", str(path)]
    monkeypatch.setattr(sys, "argv", base + ["create", "task", "review", "--project", "studio",
                                            "--confirm", "--priority", "high",
                                            "--due", "2090-04-03T20:00:00+06:00"])
    memory_cli.main()
    ident = json.loads(capsys.readouterr().out)
    memory = memory_cli.local_memory(path)
    assert json.loads(memory.view(ident)["planning"]) == {
        "priority": "high", "state": "open", "due": "2090-04-03T14:00:00.000000+00:00"}
    monkeypatch.setattr(sys, "argv", base + ["update", ident, "--version", "1", "--confirm",
                                            "--clear-due", "--plan-state", "done"])
    memory_cli.main()
    assert json.loads(memory.view(ident)["planning"]) == {"priority": "high", "state": "done", "due": None}
    assert [row["revision"] for row in memory.history(ident)] == [2, 1]


def test_natural_progress_reads_owner_records_without_chat_dispatch(service):
    server, provider, req = service()
    engine = server.engine
    cookie = login(req)
    task = engine.memory.save("task", "museum", "label-trays", "Label the archive trays.",
                              confirmed=True, planning={"state": "done"})
    todo = engine.memory.save("task", "museum", "inventory", "Check the cabinet inventory.",
                              confirmed=True, planning={"state": "open"})
    engine.memory.save("decision", "museum", "lighting", "Use the low-light display.",
                       confirmed=True)
    engine.memory.save("task", "studio", "other", "Other project canary.",
                       confirmed=True, planning={"state": "done"})
    chat = engine.store.create()["id"]
    record_turn(engine.store, chat, "Review the inventory.", answer="UNVERIFIED: Everything is complete.")
    path = f"conversations/{chat}/messages"

    cases = [
        ("What have we completed for project museum?", "recent_tasks", task),
        ("What’s the progress for project museum?", "recent_tasks", task),
        ("What did we decide for project museum?", "decisions", "lighting"),
        ("What should we do next for project museum?", "next_action", todo),
    ]
    for query, field, expected in cases:
        status, body = invoke(req, query, cookie)
        assert status == 200 and body["project"] == "museum" and body["advisory_only"]
        recorded = body[field]
        if field == "next_action":
            assert recorded["task"]["id"] == expected
        else:
            assert expected in {row["id"] for row in recorded} | {row["topic"] for row in recorded}
        assert not any(secret in json.dumps(body) for secret in ("Other project", "UNVERIFIED"))
        assert req("POST", path, dict(text=query, request_id=str(uuid4()),
                   approved_provider="Gemini", approved_context=True), cookie)[0] == 409

    completed = cases[0][0]
    assert invoke(req, completed, cookie)[1]["recent_tasks"][0]["id"] == task
    assert len(invoke(req, completed, cookie)[1]["recent_tasks"]) == 1
    assert invoke(req, "What have we completed for project museum and studio?", cookie,
                  conversation=chat)[1]["error"] == "explicit_project_required"
    assert invoke(req, "What have we completed for project unknown?", cookie)[1]["recent_tasks"] == []
    assert req("POST", "productivity/review", {"query": completed})[0] == 401
    assert req("POST", "productivity/review", {"query": completed}, cookie,
               {"Origin": "https://fixture.invalid"})[0] == 403
    assert len(engine.store.chat(chat)["messages"]) == 2
    assert provider.calls == 0


def test_completion_freshness_rechecks_snapshot_review_and_grants(service):
    server, provider, req = service()
    planner = server.engine.planner
    ws = planner.ws
    space = ws.create({"kind": "pentest", "name": "Scoped review"})["id"]
    target = ws.add(space, "target", {"host": "fixture.example"})["id"]
    ws.add(space, "authorization", dict(target=target, written_permission="Fixture scope",
           rules_of_engagement="Stored evidence only", expires="2099-01-01T00:00:00Z",
           operations=["assessment_plan", "evidence_review"], approve=True))
    finding = ws.add(space, "finding", dict(target=target, title="Fixture", description="Recorded review"))["id"]
    ws.add(space, "evidence", dict(finding=finding, name="Original", text="Private evidence canary"))
    cookie = login(req)
    query = f"What have we completed for project {space}?"

    def result():
        status, body = invoke(req, query, cookie)
        assert status == 200
        assert "Private evidence canary" not in json.dumps(body)
        return {row["id"]: row["freshness"] for row in body["assessment_tasks"]["records"]}

    def complete(goal="review_evidence"):
        task = planner.create(space, dict(finding=finding, goal=goal))
        planner.action(space, task["id"], "approve", {"approve": True})
        for step in task["steps"]:
            planner.action(space, task["id"], "advance", {"step": step["capability"]})
        return task["id"]

    unreviewed = complete()
    assert result() == {unreviewed: "unverified"}
    snapshot = ws.assessment(space, finding)["snapshot"]
    review = dict(snapshot=snapshot, approve=True, outcome="verified", cvss_score=None, cvss_version=None)
    ws.assessment(space, finding, review | {"reason": "Initial review"})
    verified = complete()
    legacy = complete()
    references = complete("research_remediation")
    with server.engine.store.tx() as db:
        db.execute("UPDATE agent_tasks SET plan=json_remove(plan,'$.result.review_digest') WHERE id=?", (legacy,))
    with server.engine.store.tx(False) as db:
        before = [tuple(row) for row in db.execute("SELECT * FROM agent_tasks")]
    expected = {verified: "current_verified", unreviewed: "unverified",
                legacy: "unverified", references: "unverified"}
    assert result() == result() == expected
    with server.engine.store.tx(False) as db:
        assert [tuple(row) for row in db.execute("SELECT * FROM agent_tasks")] == before
    ws.assessment(space, finding, review | {"reason": "Revised interpretation", "outcome": "inconclusive"})
    assert result()[verified] == "stale"
    ws.add(space, "evidence", dict(finding=finding, name="New", text="Contradictory fixture observation"))
    assert result() == dict.fromkeys(expected, "stale")
    with server.engine.store.tx() as db:
        db.execute("UPDATE agent_tasks SET expires=0 WHERE id=?", (verified,))
    assert verified not in result()
    ws.add(space, "revocation", dict(target=target, reason="Fixture window closed"))
    assert result() == {}
    assert provider.calls == 0
