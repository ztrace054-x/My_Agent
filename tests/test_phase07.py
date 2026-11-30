import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from langgraph.types import Command

from app.providers import MockAssessment
from app.security.audit import ApprovalAudit, digest
from app.security.checkpoint import CheckpointAudit
from app.workflows.review import build_review_graph

POLICY = {"version": 1, "allowed_assets": ["sample", "retired"], "excluded_assets": ["retired"]}
EVIDENCE = {"owner_status": "missing", "observation": "Inventory note. password=TEST_ONLY_SECRET"}
INPUT = {"asset_id": "sample", "evidence": EVIDENCE}
CONFIG = {"configurable": {"thread_id": "v7:test"}}
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def audit(tmp_path):
    store = CheckpointAudit(tmp_path / "audit.sqlite3", tmp_path / "checkpoint.json")
    ApprovalAudit(store.path).verify()
    store.enroll()
    return store


def test_approval_bound_to_sanitized_assessment(audit):
    graph = build_review_graph(POLICY, audit=audit, provider=MockAssessment())
    pending = graph.invoke(INPUT, config=CONFIG)
    preview = pending["__interrupt__"][0].value
    assert "TEST_ONLY_SECRET" not in str(pending)
    assert "Possible missing inventory owner" in preview["observation"]
    assert "Confidence: unverified" in preview["observation"]
    assert "draft" not in pending
    assert audit.verify() == 0
    assert graph.invoke(INPUT, config=CONFIG)["status"] == "invalid_transition"
    decision = Command(resume={"accepted": True, "reviewer": "Reviewer"})
    result = graph.invoke(decision, config=CONFIG)
    assert result["status"] == "drafted"
    assert preview["observation"] in result["draft"]
    assert graph.invoke(decision, config=CONFIG)["status"] == "invalid_transition"
    assert audit.verify() == 1
    with sqlite3.connect(audit.path) as connection:
        event = json.loads(connection.execute("SELECT payload FROM events").fetchone()[0])
    assert event["evidence_sha256"] == digest(preview["observation"])
    assert len(event["policy_sha256"]) == 64


@pytest.mark.parametrize(
    ("submission", "status"),
    [
        ({**INPUT, "asset_id": "retired"}, "out_of_scope"),
        ({**INPUT, "asset_id": "other"}, "out_of_scope"),
        ({**INPUT, "extra": 1}, "invalid_submission"),
        ({**INPUT, "evidence": {}}, "invalid_evidence"),
        ({**INPUT, "evidence": {**EVIDENCE, "observation": " "}}, "invalid_evidence"),
    ],
)
def test_early_gates(audit, submission, status):
    class MustNotRun:
        def assess(self, evidence):
            pytest.fail("Provider called on an invalid request")

    graph = build_review_graph(POLICY, audit=audit, provider=MustNotRun())
    result = graph.invoke(submission, config=CONFIG)
    assert result["status"] == status
    assert "__interrupt__" not in result


@pytest.mark.parametrize("policy", [{}, {**POLICY, "allowed_assets": ["sample", "sample"]}])
def test_invalid_policy(audit, policy):
    with pytest.raises(ValueError):
        build_review_graph(policy, audit=audit, provider=MockAssessment())


@pytest.mark.parametrize(("error", "status"), [(RuntimeError, "provider_failure"), (TimeoutError, "provider_timeout")])
def test_provider_errors(audit, error, status):
    class FailingProvider:
        def assess(self, evidence):
            raise error("private provider detail")

    graph = build_review_graph(POLICY, audit=audit, provider=FailingProvider())
    result = graph.invoke(INPUT, config=CONFIG)
    assert result["status"] == status
    assert "__interrupt__" not in result
    assert "private provider detail" not in str(result)


def test_rejected_review(audit):
    graph = build_review_graph(POLICY, audit=audit, provider=MockAssessment())
    assert graph.invoke(INPUT, config=CONFIG)["__interrupt__"]
    result = graph.invoke(Command(resume={"accepted": False, "reviewer": "Reviewer"}), config=CONFIG)
    assert result["status"] == "declined"
    assert "draft" not in result
    assert audit.verify() == 1


def test_demo_and_duplicate_cli_request(tmp_path):
    args = [
        sys.executable, "-m", "app", "--phase07", "--request-id", "demo",
        "--scope", "config/scope.versioned.example.json",
        "--input", "config/phase07.example.json", "--audit-db", str(tmp_path / "demo.sqlite3"),
    ]
    first = subprocess.run(args, check=False, cwd=ROOT, input="Demo Reviewer\nyes\n", text=True, capture_output=True)
    assert first.returncode == 0, first.stderr
    assert "Defensive review draft" in first.stdout
    duplicate = subprocess.run(args, check=False, cwd=ROOT, input="Demo Reviewer\nyes\n", text=True, capture_output=True)
    assert duplicate.returncode == 2
    assert "Defensive review draft" not in duplicate.stdout
