"""Typed projection and strict, final-byte request serialization."""

import json
import re
from typing import Any

from app.advisory.contracts import EvidenceFact, RequestProjection, SyntheticFixture
from app.advisory.errors import RequestError
from app.advisory.fixtures import FIXTURE_ID, FIXTURE_SHA256, FIXTURE_VERSION
from app.advisory.security import require_clean_request_bytes

REQUEST_SCHEMA_VERSION = 1
MAX_REQUEST_BYTES = 2048
REQUEST_ID_PATTERN = re.compile(r"req_[A-Za-z0-9][A-Za-z0-9_-]{0,59}\Z")
_REQUEST_KEYS = {
    "schema_version", "request_id", "fixture_id", "fixture_version", "fixture_sha256", "facts"
}
_FACT_KEYS = {"evidence_ref", "fact_type", "value"}


def validate_request_id(request_id: object) -> str:
    if type(request_id) is not str or not REQUEST_ID_PATTERN.fullmatch(request_id):
        raise RequestError("request_id_invalid")
    return request_id


def project_fixture(fixture: SyntheticFixture, request_id: str) -> RequestProjection:
    if type(fixture) is not SyntheticFixture:
        raise RequestError("fixture_projection_type_invalid")
    request_id = validate_request_id(request_id)
    return RequestProjection(
        schema_version=REQUEST_SCHEMA_VERSION,
        request_id=request_id,
        fixture_id=fixture.fixture_id,
        fixture_version=fixture.version,
        fixture_sha256=fixture.sha256,
        facts=tuple(fixture.facts),
    )


def _projection_document(projection: RequestProjection) -> dict[str, Any]:
    if type(projection) is not RequestProjection:
        raise RequestError("projection_type_invalid")
    if type(projection.schema_version) is not int or projection.schema_version != REQUEST_SCHEMA_VERSION:
        raise RequestError("request_schema_unsupported")
    request_id = validate_request_id(projection.request_id)
    if (projection.fixture_id != FIXTURE_ID
            or type(projection.fixture_version) is not int
            or projection.fixture_version != FIXTURE_VERSION
            or projection.fixture_sha256 != FIXTURE_SHA256):
        raise RequestError("projection_metadata_unregistered")
    if type(projection.facts) is not tuple or len(projection.facts) != 1:
        raise RequestError("projection_facts_invalid")
    facts: list[dict[str, str]] = []
    seen_refs: set[str] = set()
    for fact in projection.facts:
        if type(fact) is not EvidenceFact:
            raise RequestError("projection_fact_type_invalid")
        if (type(fact.evidence_ref) is not str
                or type(fact.fact_type) is not str
                or type(fact.value) is not str
                or fact.evidence_ref != "E1"
                or fact.evidence_ref in seen_refs
                or fact.fact_type != "declared_owner_status"
                or fact.value != "missing"):
            raise RequestError("projection_fact_invalid")
        seen_refs.add(fact.evidence_ref)
        facts.append({
            "evidence_ref": fact.evidence_ref,
            "fact_type": fact.fact_type,
            "value": fact.value,
        })
    return {
        "schema_version": REQUEST_SCHEMA_VERSION,
        "request_id": request_id,
        "fixture_id": projection.fixture_id,
        "fixture_version": projection.fixture_version,
        "fixture_sha256": projection.fixture_sha256,
        "facts": facts,
    }


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("nonfinite_json_number")


def validate_final_request_bytes(payload: bytes) -> dict[str, Any]:
    if type(payload) is not bytes:
        raise RequestError("serialized_request_type_invalid")
    if len(payload) > MAX_REQUEST_BYTES:
        raise RequestError("request_too_large")
    require_clean_request_bytes(payload)
    try:
        decoded = json.loads(
            payload.decode("utf-8", errors="strict"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise RequestError("serialized_request_invalid") from None
    if type(decoded) is not dict or decoded.keys() != _REQUEST_KEYS:
        raise RequestError("serialized_request_fields_invalid")
    if (type(decoded["schema_version"]) is not int
            or decoded["schema_version"] != REQUEST_SCHEMA_VERSION
            or type(decoded["request_id"]) is not str
            or not REQUEST_ID_PATTERN.fullmatch(decoded["request_id"])
            or decoded["fixture_id"] != FIXTURE_ID
            or type(decoded["fixture_version"]) is not int
            or decoded["fixture_version"] != FIXTURE_VERSION
            or decoded["fixture_sha256"] != FIXTURE_SHA256):
        raise RequestError("serialized_request_metadata_invalid")
    # The required req_ prefix hides a leading credential from raw token-boundary checks.
    require_clean_request_bytes(decoded["request_id"].removeprefix("req_").encode("ascii"))
    if type(decoded["facts"]) is not list or len(decoded["facts"]) != 1:
        raise RequestError("serialized_request_facts_invalid")
    refs: set[str] = set()
    for fact in decoded["facts"]:
        if type(fact) is not dict or fact.keys() != _FACT_KEYS:
            raise RequestError("serialized_request_fact_fields_invalid")
        ref = fact["evidence_ref"]
        if (type(ref) is not str or ref != "E1"
                or ref in refs or type(fact["fact_type"]) is not str
                or fact["fact_type"] != "declared_owner_status"
                or type(fact["value"]) is not str
                or fact["value"] != "missing"):
            raise RequestError("serialized_request_fact_invalid")
        refs.add(ref)
    return decoded


def serialize_request(projection: RequestProjection) -> bytes:
    document = _projection_document(projection)
    try:
        payload = json.dumps(
            document,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError):
        raise RequestError("request_serialization_failed") from None
    # Re-parse and validate the exact bytes that would cross the boundary.
    validate_final_request_bytes(payload)
    return payload
