import hashlib
import json

import pytest

from app.advisory.contracts import RequestProjection
from app.advisory.errors import FixtureError, RequestError
from app.advisory.fixtures import FIXTURE_ID, FIXTURE_SHA256, SyntheticFixtureRegistry
from app.advisory.serialization import (
    project_fixture,
    serialize_request,
    validate_final_request_bytes,
)


def test_registered_fixture_is_fixed_typed_and_digest_verified():
    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    assert fixture.fixture_id == FIXTURE_ID
    assert fixture.version == 1
    assert fixture.sha256 == FIXTURE_SHA256
    assert fixture.facts[0].evidence_ref == "E1"
    assert fixture.facts[0].fact_type == "declared_owner_status"
    assert fixture.facts[0].value == "missing"


def test_unregistered_fixture_is_rejected():
    with pytest.raises(FixtureError, match="unknown_fixture"):
        SyntheticFixtureRegistry().load("operator-says-synthetic")


def test_changed_fixture_digest_is_rejected(tmp_path, monkeypatch):
    import app.advisory.fixtures as fixtures

    changed = tmp_path / "changed.json"
    changed.write_text(
        json.dumps({
            "fixture_id": FIXTURE_ID,
            "version": 1,
            "facts": [{"evidence_ref": "E1", "fact_type": "declared_owner_status", "value": "listed"}],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(fixtures, "FIXTURE_PATH", changed)
    with pytest.raises(FixtureError, match="fixture_digest_mismatch"):
        SyntheticFixtureRegistry().load(FIXTURE_ID)


def test_fixture_duplicate_json_keys_are_rejected(tmp_path, monkeypatch):
    import app.advisory.fixtures as fixtures

    changed = tmp_path / "duplicate.json"
    changed.write_text(
        '{"fixture_id":"synthetic-ownership-missing-v1","version":1,"version":1,"facts":[]}',
        encoding="utf-8",
    )
    # Digest verification is deliberately first; pin the test bytes to reach strict parsing.
    import hashlib
    monkeypatch.setattr(fixtures, "FIXTURE_PATH", changed)
    monkeypatch.setattr(fixtures, "FIXTURE_SHA256", hashlib.sha256(changed.read_bytes()).hexdigest())
    with pytest.raises(FixtureError, match="fixture_invalid_json"):
        SyntheticFixtureRegistry().load(FIXTURE_ID)


def test_projection_and_final_bytes_are_minimal_and_canonical():
    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    payload = serialize_request(project_fixture(fixture, "req_CONTROL_MARKER_09B"))
    document = validate_final_request_bytes(payload)
    assert b"req_CONTROL_MARKER_09B" in payload
    assert document["facts"] == [{
        "evidence_ref": "E1", "fact_type": "declared_owner_status", "value": "missing"
    }]
    assert set(document) == {
        "schema_version", "request_id", "fixture_id", "fixture_version", "fixture_sha256", "facts"
    }
    for forbidden in (b"observation", b"asset_name", b"reviewer", b"uid", b"filesystem", b"approval_history"):
        assert forbidden not in payload
    assert hashlib.sha256(payload).hexdigest()


def test_request_projection_rejects_non_projection_objects():
    with pytest.raises(RequestError, match="projection_type_invalid"):
        serialize_request({"request_id": "req_valid_123"})


def test_invalid_request_id_is_rejected():
    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    with pytest.raises(RequestError, match="request_id_invalid"):
        project_fixture(fixture, "../tmp/secret")


def test_final_request_validator_rejects_duplicate_keys_and_extra_fields():
    duplicate = (
        b'{"schema_version":1,"schema_version":1,"request_id":"req_valid_123",'
        b'"fixture_id":"synthetic-ownership-missing-v1","fixture_version":1,'
        b'"fixture_sha256":"' + b"a" * 64 + b'","facts":[]}'
    )
    with pytest.raises(RequestError, match="serialized_request_invalid"):
        validate_final_request_bytes(duplicate)

    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    doc = json.loads(serialize_request(project_fixture(fixture, "req_valid_123")))
    doc["reviewer_uid"] = 1001
    with pytest.raises(RequestError, match="serialized_request_fields_invalid"):
        validate_final_request_bytes(json.dumps(doc).encode())


def test_secret_marker_is_blocked_by_final_serialized_byte_guard():
    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    projection = project_fixture(fixture, "req_FORBIDDEN_SECRET_MARKER_09B")
    with pytest.raises(RequestError, match="secret_marker_detected"):
        serialize_request(projection)


def test_projection_cannot_relabel_registered_fixture_or_fact():
    from dataclasses import replace

    from app.advisory.contracts import EvidenceFact

    fixture = SyntheticFixtureRegistry().load(FIXTURE_ID)
    projection = project_fixture(fixture, "req_registered_09b")
    with pytest.raises(RequestError, match="projection_metadata_unregistered"):
        serialize_request(replace(projection, fixture_id="synthetic-real-asset-v1"))
    altered = replace(
        projection,
        facts=(EvidenceFact(evidence_ref="E2", fact_type="declared_owner_status", value="missing"),),
    )
    with pytest.raises(RequestError, match="projection_fact_invalid"):
        serialize_request(altered)
