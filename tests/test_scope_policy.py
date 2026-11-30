import json

import pytest
from langgraph.types import Command

from app import __main__ as cli
from app.security.scope_policy import (
    ScopeDecisionEngine,
    ScopePolicyLoader,
    ScopeRequest,
)
from app.workflows.review import build_review_graph

POLICY = {
    "version": 1,
    "allowed_assets": ["inventory", "retired"],
    "excluded_assets": ["retired", "quarantined"],
}


@pytest.mark.parametrize(("asset", "allowed", "reason"), [
    ("inventory", True, "allowed"),
    ("unknown", False, "unknown_asset"),
    ("inventory-other", False, "unknown_asset"),
    ("quarantined", False, "excluded_asset"),
    ("retired", False, "excluded_asset"),
    ("Inventory", False, "invalid_asset_id"),
    (False, False, "invalid_asset_id"),
])
def test_decisions(asset, allowed, reason):
    engine = ScopeDecisionEngine(ScopePolicyLoader.validate(POLICY))
    request = ScopeRequest(asset_id=asset)
    decision = engine.decide(request)
    assert decision.model_dump() == {
        "allowed": allowed, "reason_code": reason, "policy_version": 1,
    }
    assert engine.decide(request) == decision


@pytest.mark.parametrize("data", [
    {},
    {"version": 1},
    {"allowed_assets": ["inventory"], "excluded_assets": []},
    {**POLICY, "version": 2},
    {**POLICY, "version": True},
    {**POLICY, "version": "1"},
    {**POLICY, "allowed_assets": []},
    {**POLICY, "allowed_assets": "inventory"},
    {**POLICY, "allowed_assets": [7]},
    {**POLICY, "excluded_assets": ["*"]},
    {**POLICY, "unknown": True},
])
def test_invalid_policies(data):
    with pytest.raises(ValueError, match="Invalid scope configuration"):
        ScopePolicyLoader.validate(data)


@pytest.mark.parametrize(("source", "error"), [
    ('{"version":1,"version":1,"allowed_assets":["inventory"]}', "Duplicate JSON key"),
    ('{"version":1,', "Malformed UTF-8 JSON"),
])
def test_loader_rejects_bad_json(tmp_path, source, error):
    path = tmp_path / "policy.json"
    path.write_text(source)
    with pytest.raises(ValueError, match=error):
        ScopePolicyLoader.load(path)


def test_loader_supports_local_v1_and_legacy(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(POLICY))
    assert ScopePolicyLoader.load(path).excluded_assets == ("retired", "quarantined")
    path.write_text('{"allowed_assets":["inventory"]}')
    assert ScopePolicyLoader.load(path).version == 1


@pytest.mark.parametrize(("asset", "reason"), [
    ("retired", "excluded_asset"), ("unknown", "unknown_asset"),
])
def test_rejected_asset_blocks_cli_prompt(tmp_path, monkeypatch, capsys, asset, reason):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(POLICY))
    submission = tmp_path / "submission.json"
    submission.write_text(json.dumps({"asset_id": asset, "observation": "Fixture"}))
    monkeypatch.setattr("sys.argv", ["app", "--scope", str(policy), "--input", str(submission)])
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Approval prompt reached"))
    assert cli.main() == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert json.loads(captured.err) == {
        "status": "out_of_scope",
        "scope_decision": {"allowed": False, "reason_code": reason, "policy_version": 1},
    }


def test_allowed_scope_still_requires_approval():
    graph = build_review_graph(POLICY)
    config = {"configurable": {"thread_id": "scope-test"}}
    result = graph.invoke({"asset_id": "inventory", "observation": "Fixture"}, config=config)
    assert result["__interrupt__"][0].value["scope_decision"]["policy_version"] == 1
    assert "draft" not in result
    result = graph.invoke(Command(resume={"accepted": True, "reviewer": "QA"}), config=config)
    assert result["status"] == "drafted"
    assert result["scope_decision"]["reason_code"] == "allowed"
