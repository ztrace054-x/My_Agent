import json

import pytest

from app.advisory import AdvisoryCoordinator, OfflineFakeTransport
from app.advisory.fixtures import FIXTURE_ID

REQUEST_ID = "req_validation_09b"


def valid_document():
    return {
        "schema_version": 1,
        "request_id": REQUEST_ID,
        "inferences": [{
            "code": "ownership_review_may_be_needed",
            "evidence_refs": ["E1"],
            "confidence": 0.5,
            "uncertainty_code": "synthetic_metadata_only",
        }],
        "limitations": ["synthetic_fixture_only"],
        "remediation_codes": ["verify_inventory_owner"],
    }


def run_response(raw):
    return AdvisoryCoordinator(OfflineFakeTransport(response_bytes=raw)).coordinate(
        fixture_id=FIXTURE_ID, request_id=REQUEST_ID
    )


def encoded(document):
    return json.dumps(document, separators=(",", ":")).encode()


@pytest.mark.parametrize("raw", [b"not-json", b"{", b"\xff", b"{} trailing"])
def test_malformed_or_truncated_json_is_rejected(raw):
    result = run_response(raw)
    assert result.status == "invalid_response"
    assert result.result is None


def test_duplicate_json_keys_are_rejected():
    raw = (
        b'{"schema_version":1,"schema_version":1,"request_id":"req_validation_09b",'
        b'"inferences":[],"limitations":["synthetic_fixture_only"],"remediation_codes":["verify_inventory_owner"]}'
    )
    result = run_response(raw)
    assert result.status == "invalid_response"
    assert result.detail_code == "response_json_invalid"


def test_extra_fields_are_rejected():
    doc = valid_document()
    doc["tool"] = "run_command"
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_fields_invalid"


@pytest.mark.parametrize("field", ["tool", "command", "approval", "authorization", "human_review_required"])
def test_authority_and_execution_fields_are_rejected(field):
    doc = valid_document()
    doc[field] = True
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_fields_invalid"


def test_unknown_evidence_reference_is_rejected():
    doc = valid_document()
    doc["inferences"][0]["evidence_refs"] = ["E99"]
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_evidence_ref_unknown"


@pytest.mark.parametrize("confidence", [True, -0.01, 1.01, "0.5", None])
def test_invalid_confidence_is_rejected(confidence):
    doc = valid_document()
    doc["inferences"][0]["confidence"] = confidence
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_confidence_invalid"


def test_nonfinite_confidence_is_rejected():
    raw = encoded(valid_document()).replace(b"0.5", b"NaN")
    result = run_response(raw)
    assert result.status == "invalid_response"
    assert result.detail_code == "response_json_invalid"


def test_unsupported_inference_claim_is_rejected():
    doc = valid_document()
    doc["inferences"][0]["code"] = "confirmed_vulnerability"
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_claim_unsupported"


def test_missing_uncertainty_code_is_rejected():
    doc = valid_document()
    del doc["inferences"][0]["uncertainty_code"]
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_inference_fields_invalid"


def test_synthetic_limitation_is_mandatory():
    doc = valid_document()
    doc["limitations"] = ["no_asset_context"]
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_synthetic_limitation_missing"


def test_secret_in_response_is_rejected_without_logging_secret(caplog):
    doc = valid_document()
    doc["request_id"] = "req_FORBIDDEN_SECRET_MARKER_09B"
    raw = encoded(doc)
    caplog.set_level("WARNING")
    result = run_response(raw)
    assert result.status == "invalid_response"
    assert result.detail_code == "secret_marker_detected"
    assert "FORBIDDEN_SECRET_MARKER" not in caplog.text


def test_response_identity_mismatch_is_rejected():
    doc = valid_document()
    doc["request_id"] = "req_other_09b"
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_request_identity_mismatch"


def test_identity_derivation_failure_keeps_evidence_and_marks_uncertainty(monkeypatch):
    import app.advisory.identity as identity

    def fail_identity(_value):
        raise OSError("private identity-store failure")

    monkeypatch.setattr(identity, "_canonical_digest", fail_identity)
    result = run_response(encoded(valid_document()))
    assert result.status == "completed"
    assert result.result is not None
    assert result.result.finding_id is None
    assert result.result.observation_id is None
    assert result.result.deduplication_status == "uncertain"
    assert "No observations were merged or discarded" in result.result.deduplication_uncertainty
    assert result.result.supplied_facts[0].evidence_ref == "E1"


def test_finding_identity_is_stable_and_observation_identity_is_separate():
    from app.advisory.identity import derive_identity

    first = derive_identity(
        fixture_id="synthetic-ownership-missing-v1",
        fixture_sha256="a" * 64,
        evidence_ref="E1",
    )
    second = derive_identity(
        fixture_id="synthetic-ownership-missing-v1",
        fixture_sha256="b" * 64,
        evidence_ref="E1",
    )
    assert first.finding_id == second.finding_id
    assert first.observation_id != second.observation_id
    assert first.finding_id != first.observation_id


def test_oversized_integer_confidence_is_rejected_without_exception():
    doc = valid_document()
    doc["inferences"][0]["confidence"] = 10 ** 500
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_confidence_invalid"


def test_nested_tool_instruction_is_rejected():
    doc = valid_document()
    doc["inferences"][0]["tool"] = {"name": "run_command"}
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_inference_fields_invalid"


def test_model_cannot_supply_confirmed_facts():
    doc = valid_document()
    doc["facts"] = [{"evidence_ref": "E1", "value": "owner_is_unassigned"}]
    result = run_response(encoded(doc))
    assert result.status == "invalid_response"
    assert result.detail_code == "response_fields_invalid"
