import json
import logging
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.advisory import AdvisoryCoordinator, OfflineFakeTransport
from app.advisory.fixtures import FIXTURE_ID

REQUEST_ID = "req_acceptance_09b"


def response_document(request_id=REQUEST_ID):
    return {
        "schema_version": 1,
        "request_id": request_id,
        "inferences": [{
            "code": "ownership_review_may_be_needed",
            "evidence_refs": ["E1"],
            "confidence": 0.62,
            "uncertainty_code": "synthetic_metadata_only",
        }],
        "limitations": ["synthetic_fixture_only", "no_external_validation"],
        "remediation_codes": ["verify_inventory_owner", "confirm_responsible_team"],
    }


def response_bytes(document=None):
    return json.dumps(document or response_document(), separators=(",", ":")).encode()


def test_valid_contract_returns_separated_facts_inferences_and_remediation():
    transport = OfflineFakeTransport()
    coordinator = AdvisoryCoordinator(transport)
    outcome = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)

    assert outcome.status == "completed"
    assert outcome.result is not None
    result = outcome.result
    assert result.supplied_facts[0].statement == "Declared owner status is missing."
    assert result.supplied_facts[0].evidence_ref == "E1"
    assert result.proposed_inferences[0].statement == "This record may need an ownership review."
    assert result.proposed_inferences[0].evidence_refs == ("E1",)
    assert result.proposed_inferences[0].confidence == 0.62
    assert "not been independently verified" in result.proposed_inferences[0].uncertainty
    assert result.defensive_remediation
    assert result.limitations
    assert result.human_review_required is True
    assert result.provenance.transport == "offline_fake"
    assert result.provenance.fixture_id == FIXTURE_ID
    assert result.finding_id and result.observation_id
    assert result.finding_id != result.observation_id
    assert result.deduplication_status == "not_attempted"
    assert "not performed" in result.deduplication_uncertainty

    assert transport.dispatch_attempts == 1
    assert len(transport.sent_requests) == 1
    assert transport.request_sizes == [len(transport.sent_requests[0])]
    assert transport.outcomes == ["response"]
    assert outcome.request_bytes == len(transport.sent_requests[0])
    assert outcome.response_bytes == transport.response_sizes[0]
    assert outcome.transport_attempts == 1


def test_control_marker_survives_where_request_id_schema_allows_it():
    transport = OfflineFakeTransport()
    outcome = AdvisoryCoordinator(transport).coordinate(
        fixture_id=FIXTURE_ID, request_id="req_CONTROL_MARKER_09B"
    )
    assert outcome.status == "completed"
    assert b"req_CONTROL_MARKER_09B" in transport.sent_requests[0]


def test_forbidden_secret_marker_is_rejected_before_transport_and_not_logged(caplog):
    transport = OfflineFakeTransport()
    coordinator = AdvisoryCoordinator(transport)
    caplog.set_level(logging.WARNING)
    outcome = coordinator.coordinate(
        fixture_id=FIXTURE_ID, request_id="req_FORBIDDEN_SECRET_MARKER_09B"
    )
    assert outcome.status == "secret_rejected"
    assert transport.dispatch_attempts == 0
    assert transport.sent_requests == []
    assert "FORBIDDEN_SECRET_MARKER" not in caplog.text
    assert "FORBIDDEN_SECRET_MARKER" not in str(outcome)


def test_oversized_request_is_rejected_before_transport(monkeypatch):
    import app.advisory.serialization as serialization

    transport = OfflineFakeTransport()
    monkeypatch.setattr(serialization, "MAX_REQUEST_BYTES", 1)
    outcome = AdvisoryCoordinator(transport).coordinate(
        fixture_id=FIXTURE_ID, request_id=REQUEST_ID
    )
    assert outcome.status == "request_too_large"
    assert transport.dispatch_attempts == 0
    assert transport.sent_requests == []


def test_duplicate_request_identity_is_not_dispatched_twice():
    transport = OfflineFakeTransport()
    coordinator = AdvisoryCoordinator(transport)
    first = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)
    second = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)
    assert first.status == "completed"
    assert second.status == "duplicate_request"
    assert transport.dispatch_attempts == 1


def test_reused_request_id_with_different_fixture_identity_conflicts():
    transport = OfflineFakeTransport()
    coordinator = AdvisoryCoordinator(transport)
    assert coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID).status == "completed"
    conflict = coordinator.coordinate(fixture_id="synthetic-other-v1", request_id=REQUEST_ID)
    assert conflict.status == "request_identity_conflict"
    assert transport.dispatch_attempts == 1


@pytest.mark.parametrize("request_id", ["../secret", "", "req_", "req_space not allowed"])
def test_invalid_request_ids_never_dispatch(request_id):
    transport = OfflineFakeTransport()
    outcome = AdvisoryCoordinator(transport).coordinate(fixture_id=FIXTURE_ID, request_id=request_id)
    assert outcome.status == "invalid_request"
    assert transport.dispatch_attempts == 0


def test_unknown_fixture_never_dispatches():
    transport = OfflineFakeTransport()
    outcome = AdvisoryCoordinator(transport).coordinate(
        fixture_id="real-asset-import", request_id=REQUEST_ID
    )
    assert outcome.status == "invalid_fixture"
    assert transport.dispatch_attempts == 0


def test_fake_transport_subclass_cannot_be_injected():
    class NetworkLookingTransport(OfflineFakeTransport):
        def send(self, request_bytes):
            raise AssertionError("must never be called")

    with pytest.raises(TypeError, match="offline_fake_transport_required"):
        AdvisoryCoordinator(NetworkLookingTransport())


@pytest.mark.parametrize(
    ("failure", "expected", "transport_outcome"),
    [("timeout", "transport_timeout", "timeout"), ("failure", "transport_failure", "failure")],
)
def test_transport_failures_are_terminal_and_never_fallback(failure, expected, transport_outcome):
    transport = OfflineFakeTransport(failure=failure)
    coordinator = AdvisoryCoordinator(transport)
    outcome = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)
    assert outcome.status == expected
    assert transport.dispatch_attempts == 1
    assert transport.outcomes == [transport_outcome]
    assert coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID).status == "duplicate_request"
    assert transport.dispatch_attempts == 1


def test_coordinator_rejects_a_response_larger_than_limit(monkeypatch):
    import app.advisory.validation as validation

    monkeypatch.setattr(validation, "MAX_RESPONSE_BYTES", 8)
    transport = OfflineFakeTransport(response_bytes=b" " * 9)
    outcome = AdvisoryCoordinator(transport).coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)
    assert outcome.status == "invalid_response"
    assert outcome.detail_code == "response_too_large"
    assert transport.dispatch_attempts == 1


def test_non_string_fixture_identity_is_rejected_without_dispatch():
    transport = OfflineFakeTransport()
    outcome = AdvisoryCoordinator(transport).coordinate(  # type: ignore[arg-type]
        fixture_id=["fixture"], request_id=REQUEST_ID
    )
    assert outcome.status == "invalid_fixture"
    assert transport.dispatch_attempts == 0


def test_concurrent_duplicate_request_id_dispatches_exactly_once():
    transport = OfflineFakeTransport()
    coordinator = AdvisoryCoordinator(transport)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(
            lambda _: coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID),
            range(8),
        ))
    assert [item.status for item in outcomes].count("completed") == 1
    assert [item.status for item in outcomes].count("duplicate_request") == 7
    assert transport.dispatch_attempts == 1
    assert len(transport.sent_requests) == 1


def test_duplicate_id_does_not_hide_a_changed_registered_fixture(monkeypatch, tmp_path):
    import app.advisory.fixtures as fixtures

    transport = OfflineFakeTransport()
    coordinator = AdvisoryCoordinator(transport)
    first = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)
    assert first.status == "completed"

    changed = tmp_path / "tampered.json"
    changed.write_text(
        json.dumps({
            "fixture_id": FIXTURE_ID,
            "version": 1,
            "facts": [{"evidence_ref": "E1", "fact_type": "declared_owner_status", "value": "listed"}],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(fixtures, "FIXTURE_PATH", changed)
    second = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=REQUEST_ID)
    assert second.status == "invalid_fixture"
    assert second.detail_code == "fixture_digest_mismatch"
    assert transport.dispatch_attempts == 1
