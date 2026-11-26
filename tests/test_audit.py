import json
import sqlite3

import pytest
from langgraph.types import Command

from app import __main__ as cli
from app.security.audit import ApprovalAudit, AuditError
from app.workflows.review import build_review_graph


@pytest.mark.parametrize("accepted", [True, False])
def test_decision_persists_without_raw_evidence(tmp_path, accepted):
    path = tmp_path / "audit.sqlite3"
    review = build_review_graph({"allowed_assets": ["fixture"]}, audit=ApprovalAudit(path))
    config = {"configurable": {"thread_id": "operation"}}
    preview = review.invoke({"asset_id": "fixture", "observation": "private evidence"}, config=config)
    assert "__interrupt__" in preview
    assert not path.exists()
    result = review.invoke(Command(resume={"accepted": accepted, "reviewer": "QA"}), config=config)
    assert result["status"] == ("drafted" if accepted else "declined")
    assert ApprovalAudit(path).verify() == 1
    with sqlite3.connect(path) as connection:
        payload = connection.execute("SELECT payload FROM events").fetchone()[0]
    event = json.loads(payload)
    assert event["accepted"] is accepted
    assert event["identity_kind"] == "self_reported"
    assert event["asset_id"] == "fixture"
    assert event["scope_decision"]["policy_version"] == 1
    assert "private evidence" not in payload


@pytest.mark.parametrize("mutation", [
    "UPDATE events SET payload = '{}'",
    "DELETE FROM events",
    "UPDATE chain_head SET count = 9",
])
def test_corruption_blocks_resume_and_preserves_database(tmp_path, mutation):
    path = tmp_path / "audit.sqlite3"
    audit = ApprovalAudit(path)
    audit.record("prior", {"accepted": False})
    review = build_review_graph({"allowed_assets": ["fixture"]}, audit=audit)
    config = {"configurable": {"thread_id": "pending"}}
    review.invoke({"asset_id": "fixture", "observation": "Note"}, config=config)
    with sqlite3.connect(path) as connection:
        connection.execute(mutation)
    original = path.read_bytes()
    with pytest.raises(AuditError):
        review.invoke(Command(resume={"accepted": True, "reviewer": "QA"}), config=config)
    assert path.read_bytes() == original


def test_duplicate_operation_rolls_back(tmp_path):
    audit = ApprovalAudit(tmp_path / "audit.sqlite3")
    audit.record("one", {"accepted": False})
    with pytest.raises(AuditError):
        audit.record("one", {"accepted": True})
    assert audit.verify() == 1


def test_missing_database_verification_does_not_create_it(tmp_path, monkeypatch, capsys):
    path = tmp_path / "missing.sqlite3"
    monkeypatch.setattr("sys.argv", ["app", "--verify-audit", "--audit-db", str(path)])
    assert cli.main() == 2
    assert json.loads(capsys.readouterr().err)["error_category"] == "audit_integrity_or_storage"
    assert not path.exists()


def test_database_removed_after_verification_cannot_be_recreated(tmp_path):
    path = tmp_path / "audit.sqlite3"
    audit = ApprovalAudit(path)
    assert audit.verify() == 0
    path.unlink()
    with pytest.raises(AuditError):
        audit.record("one", {"accepted": True})
    assert not path.exists()
