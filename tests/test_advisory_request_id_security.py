"""S001-01 regression tests using fabricated IDs and the package-owned fixture."""
import hashlib
import json
import logging
from unittest.mock import patch

import pytest

from app.advisory import AdvisoryCoordinator, OfflineFakeTransport
from app.advisory.errors import RequestError
from app.advisory.fixtures import FIXTURE_ID, FIXTURE_PATH, FIXTURE_SHA256, SyntheticFixtureRegistry
from app.advisory.serialization import project_fixture, serialize_request


@pytest.mark.parametrize("marker", [
    "ghp_" + "X" * 20,
    "sk-" + "X" * 16,
    "AKIA" + "X" * 16,
], ids=["github-shaped", "api-key-shaped", "access-key-shaped"])
def test_credential_id_is_rejected_without_a_send_or_reservation(marker, caplog):
    coordinator = AdvisoryCoordinator()
    request_id = "req_" + marker
    caplog.set_level(logging.INFO)
    with patch.object(OfflineFakeTransport, "send", autospec=True,
                      side_effect=OfflineFakeTransport.send) as send:
        for _ in range(2):
            outcome = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=request_id)
            assert outcome.status == "secret_rejected"
            assert outcome.detail_code == "secret_marker_detected"
            assert outcome.result is None
            assert marker not in repr(outcome)
        send.assert_not_called()
    assert coordinator.transport.sent_requests == []
    assert coordinator.transport.dispatch_attempts == 0
    assert request_id not in coordinator._seen
    assert marker not in caplog.text
    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    with pytest.raises(RequestError) as caught:
        serialize_request(project_fixture(fixture, request_id))
    assert str(caught.value) == "secret_marker_detected"


def test_control_packet_and_review_result_match_verified_fixture():
    coordinator = AdvisoryCoordinator()
    request_id = "req_CONTROL_MARKER_001"
    outcome = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=request_id)
    assert outcome.status == "completed"
    packet, = coordinator.transport.sent_requests
    assert json.loads(packet)["request_id"] == request_id
    # Canonical bytes recorded in the original Session 001 trace.
    assert hashlib.sha256(packet).hexdigest() == "82372385729001a9ce6dab9df58529ffabdcfb60679dc790b1f693e7f5df5906"
    assert hashlib.sha256(FIXTURE_PATH.read_bytes()).hexdigest() == FIXTURE_SHA256
    assert outcome.result is not None
    assert outcome.result.request_id == request_id
    fact, = outcome.result.supplied_facts
    assert (fact.evidence_ref, fact.statement) == ("E1", "Declared owner status is missing.")
    assert outcome.result.human_review_required is True


def test_raw_final_byte_guard_rejects_before_field_validation(monkeypatch):
    # Inject a canary only after projection so the raw serialized-byte guard must see it.
    original_dumps = json.dumps

    def add_synthetic_field(document, **kwargs):
        return original_dumps({**document, "qa_canary": "FORBIDDEN_SECRET"}, **kwargs)

    monkeypatch.setattr(json, "dumps", add_synthetic_field)
    coordinator = AdvisoryCoordinator()
    with patch.object(OfflineFakeTransport, "send", autospec=True) as send:
        outcome = coordinator.coordinate(fixture_id=FIXTURE_ID, request_id="req_benign")
        send.assert_not_called()
    assert outcome.status == "secret_rejected"
    assert outcome.detail_code == "secret_marker_detected"
    assert outcome.result is None and coordinator.transport.sent_requests == []


@pytest.mark.parametrize("request_id", ["req_ghp_notes", "req_task-owner-review", "req_AKIA_short"])
def test_benign_credential_lookalikes_remain_valid(request_id):
    coordinator = AdvisoryCoordinator()
    assert coordinator.coordinate(fixture_id=FIXTURE_ID, request_id=request_id).status == "completed"
    packet, = coordinator.transport.sent_requests
    assert json.loads(packet)["request_id"] == request_id
