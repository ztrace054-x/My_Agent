import json
from datetime import date

import pytest

from app.conversation import knowledge_packs
from app.conversation.knowledge import Knowledge
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Problem
from test_finding_triage import CVE, GHSA, imported, inventory, observed, store_github, workspace
from test_reasoning import service
from test_security_workspaces import grant


def setup(engine, kind):
    ws = Workspaces(engine.store)
    project = ws.create({"kind": kind, "name": "Fixture"})["id"]
    target = ws.add(project, "target", {"host": "report-fixture.example"})["id"]
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"],
                                          written_permission="Private authorization text"))
    return ws, project, target


def decision(ws, project, finding, *, outcome="verified", score=8.0):
    current = ws.assessment(project, finding)
    return ws.assessment(project, finding, {"snapshot": current["snapshot"], "approve": True,
                                           "outcome": outcome, "reason": "Owner fixture rationale",
                                           "cvss_score": score, "cvss_version": "3.1" if score is not None else None})


@pytest.mark.parametrize(("kind", "heading", "section"), [
    ("pentest", "Penetration testing assessment report", "Executive summary"),
    ("bug_bounty", "Bug bounty disclosure review", "Submission brief"),
])
def test_templates_distinguish_observations_hypotheses_and_owner_decisions(service, kind, heading, section):
    engine, provider = service
    ws, project, target = setup(engine, kind)
    finding = ws.add(project, "finding", {"target": target, "title": "[Click](https://fixture.invalid/)",
                                         "description": "Reported behavior\n# Forged heading <script> token=fixture-secret"})["id"]
    evidence = ws.add(project, "evidence", {"finding": finding, "name": "Observation",
                                          "text": "Raw artifact text must never appear in the export."})
    ws.add(project, "evidence", {"finding": finding, "name": "Duplicate",
                                "text": "Raw artifact text must never appear in the export."})
    decision(ws, project, finding)
    unresolved = ws.add(project, "finding", {"target": target, "title": "Pending claim",
                                            "description": "An unverified possibility"})["id"]
    result = ws.report_export(project, target, {}, engine.knowledge)
    report, md = result["report"], result["markdown"]
    assert result["approval"] is None and md.startswith("> DRAFT")
    assert f"# {heading}" in md and f"## {section}" in md
    assert report["executive_summary"]["owner_verified"] == report["executive_summary"]["unresolved"] == 1
    first, second = report["findings"]
    assert first["id"] == finding and first["disposition"] == "owner_verified"
    assert first["owner_cvss"]["score"] == 8 and first["priority"]["level"] == "expedited"
    assert first["reported_hypothesis"].startswith("Reported behavior")
    assert second["id"] == unresolved and second["disposition"] == "unreviewed" and not second["owner_cvss"]
    assert len(first["observations"]) == 1
    assert first["observations"][0]["sha256"] == evidence["data"]["sha256"]
    assert [row["stage"] for row in report["remediation_roadmap"]] == ["plan_and_verify", "reconcile_evidence"]
    assert [row["finding"] for row in report["remediation_roadmap"]] == [finding, unresolved]
    assert first["observations"][0]["id"] in md and "\\[Click\\]" in md and "&lt;script&gt;" in md
    assert "\n# Forged heading" not in md
    for forbidden in ("https://fixture.invalid/", "Private authorization text", "fixture-secret", "Raw artifact text"):
        assert forbidden not in json.dumps(result)
    assert not provider.prompts


def test_finalization_binds_exact_snapshot_and_live_scope(service):
    engine, _ = service
    ws, project, target = setup(engine, "pentest")
    finding = ws.add(project, "finding", {"target": target, "title": "Fixture", "description": "Report claim"})["id"]
    export = lambda body, **kw: ws.report_export(project, target, body, engine.knowledge, **kw)
    before = ws.history(project)
    draft = export({})
    assert export({}) == draft and ws.history(project) == before
    with pytest.raises(Problem, match="invalid_report_approval"):
        export({"snapshot": draft["snapshot"], "approve": "true"}, finalize=True)
    ws.add(project, "evidence", {"finding": finding, "name": "Observation", "text": "Changed evidence"})
    with pytest.raises(Problem, match="report_snapshot_changed"):
        export({"snapshot": draft["snapshot"], "approve": True}, finalize=True)
    assert not any(row["kind"] == "report_approval" for row in ws.history(project))
    current = export({})
    request = {"snapshot": current["snapshot"], "approve": True}
    final = export(request, finalize=True)
    assert current["report"] == final["report"] and final["markdown"].startswith("> Owner approved locally.")
    assert final["approval"] == export(request, finalize=True)["approval"]
    receipt = ws.get(project, final["approval"]["id"])
    assert receipt["data"]["snapshot"] == current["snapshot"]
    assert set(receipt["data"]) == {"snapshot", "authorization", "template"}
    assert len([row for row in ws.history(project) if row["kind"] == "report_approval"]) == 1
    ws.add(project, "revocation", {"target": target, "reason": "Withdrawn"})
    with pytest.raises(Problem, match="authorization_required"):
        export(request, finalize=True)


def test_export_reuses_versioned_triage_and_only_bundled_reference_metadata(service, workspace, tmp_path, monkeypatch):
    _, provider = service
    ws, project, target, cache = workspace
    knowledge = Knowledge(ws.store.tx)
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))
    store_github(cache)
    entry = inventory(ws, project, target, observed("1.5.0"), CVE)
    decision(ws, project, entry["finding"], score=8.0)
    original = knowledge_packs.load
    monkeypatch.setattr(knowledge_packs, "load", lambda ident: original(ident, today=date(2026, 12, 9)))
    pack = knowledge_packs.catalog(today=date(2026, 12, 9))["server-authorization"]
    knowledge.ingest_pack(pack["id"], approve=True, share=True)
    fake = tmp_path / "SORA-reference-server-authorization.md"
    fake.write_text("missing authorization workspace access control private spoof marker")
    knowledge.ingest(fake, approve=True, share=True, url=pack["url"],
                            version=knowledge_packs.indexed_version(pack))
    query = {"reference_query": "missing authorization object workspace"}
    preview = ws.report_export(project, target, query, knowledge)
    final = ws.report_export(project, target, query | {"snapshot": preview["snapshot"], "approve": True},
                             knowledge, finalize=True)
    result = final["report"]
    assert result == preview["report"] and final["approval"]
    reference, = result["references"]
    actual_doc = next(row["id"] for row in knowledge.list() if row["source"].startswith("sora-pack:"))
    assert reference["document"] == actual_doc and reference["url"] == pack["url"]
    finding, = result["findings"]
    amendment, = finding["remediation_candidates"]
    assert amendment["candidate_version"] == "1.10.0" and amendment["evidence"] == [entry["evidence"]]
    assert amendment["advisory"] == "github:" + GHSA
    assert finding["applicability"] == "potentially_affected"
    assert finding["advisories"][0]["retrieved"]
    assert "spoof marker" not in json.dumps(result) and not provider.prompts


def test_same_workspace_other_target_and_foreign_workspace_cannot_leak(service):
    engine, _ = service
    ws, project, target = setup(engine, "pentest")
    sibling = ws.add(project, "target", {"host": "separate.example"})["id"]
    _, foreign, foreign_target = setup(engine, "bug_bounty")
    for space, ident in [(project, sibling), (foreign, foreign_target)]:
        ws.add(space, "finding", {"target": ident, "title": "Unrelated finding",
                                 "description": "Marker not for this target"})
    result = ws.report_export(project, target, {}, engine.knowledge)
    assert not result["report"]["findings"] and "Unrelated finding" not in json.dumps(result)
    with pytest.raises(Problem, match="not_found"):
        ws.report_export(foreign, target, {}, engine.knowledge)
    with pytest.raises(Problem, match="authorization_required"):
        ws.report_export(project, sibling, {}, engine.knowledge)


def test_incomplete_window_is_visible_in_both_exports(service):
    from app.conversation.assessment_guidance import FINDING_LIMIT

    engine, _ = service
    ws, project, target = setup(engine, "pentest")
    for index in range(FINDING_LIMIT + 1):
        finding = ws.add(project, "finding", {"target": target, "title": f"Fixture {index}",
                                             "description": "Unconfirmed fixture"})["id"]
    for index in range(8):
        ws.add(project, "evidence", {"finding": finding, "name": "Fixture", "text": f"Observation {index}."})
    result = ws.report_export(project, target, {}, engine.knowledge)
    assert result["report"]["coverage"]["finding_window_truncated"]
    assert len(result["report"]["findings"]) == FINDING_LIMIT
    item = next(row for row in result["report"]["findings"] if row["id"] == finding)
    assert len(item["observations"]) == 6 and item["omitted_evidence_links"] == 2
    assert "window is incomplete" in result["markdown"]
    assert "valid evidence links were omitted" in result["markdown"]


@pytest.mark.parametrize("kind", ["pentest", "bug_bounty"])
def test_import_to_triage_to_export_preserves_related_inventory_provenance(
        service, tmp_path, monkeypatch, kind):
    from app.conversation.vulnerability_intelligence import CACHE_ENV, Cache

    engine, provider = service
    ws, project, target = setup(engine, kind)
    cache_dir = tmp_path / "local-advisories"
    monkeypatch.setenv(CACHE_ENV, str(cache_dir))
    store_github(Cache(cache_dir, create=True))
    ws.add(project, "plan", {"target": target, "title": "Local artifact review",
                            "notes": "Review the imported observations against the written scope."})
    claim = imported(ws, project, target, "evidence", {"version": 1, "findings": [{
        "title": "Advisory review fixture", "description": CVE,
        "evidence": "Observed behavior in the approved record.",
    }]})
    component = inventory(ws, project, target, observed("1.5.0"))
    sibling = ws.add(project, "target", {"host": "other-report-fixture.example"})["id"]
    other_inventory = inventory(ws, project, sibling, observed("1.5.0"), CVE)
    decision(ws, project, claim["finding"])
    triage = ws.assessment(project, claim["finding"], triage=True)
    assert triage["triage"]["recommendations"][0]["evidence"] == [component["evidence"]]
    guide = ws.assessment_guidance(project, target, {}, engine.memory, engine.knowledge,
                                   planner=engine.planner)
    states = {row["finding"]: row for row in guide["findings"]}
    assert states[claim["finding"]]["owner_decision"] == "verified"
    assert states[component["finding"]]["owner_decision"] is None
    preview = ws.report_export(project, target, {}, engine.knowledge)
    rows = {row["id"]: row for row in preview["report"]["findings"]}
    primary, supporting = rows[claim["finding"]], rows[component["finding"]]
    candidate, = primary["remediation_candidates"]
    assert candidate["evidence"] == [component["evidence"]]
    assert candidate["related_evidence"] == [{"finding": component["finding"], "evidence": component["evidence"]}]
    assert candidate["advisory"] == "github:" + GHSA
    assert primary["evidence_snapshot"] == triage["snapshot"]
    assert primary["observations"][0]["id"] == claim["evidence"]
    assert supporting["observations"][0]["id"] == component["evidence"]
    assert primary["disposition"] == "owner_verified" and supporting["disposition"] == "unreviewed"
    assert other_inventory["evidence"] not in json.dumps(preview)
    assert "Supporting observation from finding" in preview["markdown"]
    assert "A candidate version does not establish remediation" in preview["markdown"]
    assert "Synthetic software inventory" not in json.dumps(preview)

    approved = ws.report_export(project, target, {"snapshot": preview["snapshot"], "approve": True},
                                engine.knowledge, finalize=True)
    assert approved["report"] == preview["report"] and approved["approval"]
    decision(ws, project, component["finding"], outcome="false_positive", score=None)
    revised = ws.report_export(project, target, {}, engine.knowledge)
    row = next(row for row in revised["report"]["findings"] if row["id"] == claim["finding"])
    assert not row["remediation_candidates"]
    assert row["remediation_candidates_without_export_links"] == 1
    assert row["evidence_snapshot"] == primary["evidence_snapshot"]
    with pytest.raises(Problem, match="report_snapshot_changed"):
        ws.report_export(project, target, {"snapshot": preview["snapshot"], "approve": True},
                         engine.knowledge, finalize=True)
    assert not provider.prompts


def test_candidate_requires_an_exported_observation(service, workspace):
    engine, _ = service
    ws, project, target, cache = workspace
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))
    store_github(cache)
    inventory_row = inventory(ws, project, target, observed("1.5.0"))
    primary = imported(ws, project, target, "evidence", {"version": 1, "findings": [{
        "title": "Recorded advisory", "description": CVE, "evidence": "Synthetic behavioral record.",
    }]})["finding"]
    # The component finding is within the triage scan, but its supporting
    # observation is no longer in the six redacted links selected for export.
    for index in range(6):
        ws.add(project, "evidence", {"finding": inventory_row["finding"], "name": "Local record",
                                    "text": f"Supplemental document {index}."})
    analysis = ws.assessment(project, primary, triage=True)
    assert analysis["triage"]["recommendations"]
    result = ws.report_export(project, target, {}, engine.knowledge)
    row = next(row for row in result["report"]["findings"] if row["id"] == primary)
    assert not row["remediation_candidates"]
    assert row["remediation_candidates_without_export_links"] == 1
    assert inventory_row["evidence"] not in json.dumps(result)
    assert "supporting record was not eligible for export" in result["markdown"]


@pytest.mark.parametrize("damage", ["missing_digest", "non_text", "missing_name", "non_text_source"])
def test_malformed_stored_observation_does_not_abort_report_or_retain_approval(service, damage):
    engine, provider = service
    ws, project, target = setup(engine, "pentest")
    finding = ws.add(project, "finding", {"target": target, "title": "Synthetic policy review",
                                         "description": "Recorded condition remains provisional."})["id"]
    bad = ws.add(project, "evidence", {"finding": finding, "name": "Primary record",
                                      "text": "Prior policy observed in an approved local artifact."})
    good = ws.add(project, "evidence", {"finding": finding, "name": "Other record",
                                       "text": "Secondary record is intact."})
    decision(ws, project, finding)
    prior = ws.report_export(project, target, {}, engine.knowledge)
    assert prior["report"]["findings"][0]["disposition"] == "owner_verified"

    data = dict(bad["data"])
    if damage == "missing_digest":
        del data["sha256"]
    elif damage == "non_text":
        data["text"] = {"unexpected": "shape"}
    elif damage == "missing_name":
        del data["name"]
    else:
        data["source"] = 17
    with ws.store.tx() as db:
        db.execute("UPDATE security_records SET data=? WHERE project=? AND id=?",
                   (json.dumps(data), project, bad["id"]))

    current = ws.report_export(project, target, {}, engine.knowledge)
    row = current["report"]["findings"][0]
    assert row["disposition"] == "unreviewed" and row["owner_cvss"] is None
    assert row["integrity_failure_ids"] == [bad["id"]]
    assert [item["id"] for item in row["observations"]] == [good["id"]]
    assert good["id"] in current["markdown"]
    assert "Evidence integrity: Excluded observations: 1 (malformed or mismatched)." in current["markdown"]
    assert "Some evidence or advisory correlation could not be fully evaluated." in current["markdown"]
    assert current["snapshot"] != prior["snapshot"]
    with pytest.raises(Problem, match="report_snapshot_changed"):
        ws.report_export(project, target, {"snapshot": prior["snapshot"], "approve": True},
                         engine.knowledge, finalize=True)
    assert not provider.prompts
