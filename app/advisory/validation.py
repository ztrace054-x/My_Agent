"""Strict response validation and application-owned advisory result assembly."""

import json
import math
from typing import Any

from app.advisory.contracts import (
    AdvisoryProvenance,
    AdvisoryResult,
    ProposedInference,
    SuppliedFact,
    SyntheticFixture,
)
from app.advisory.errors import ResponseError
from app.advisory.identity import derive_identity
from app.advisory.security import require_clean_response_bytes

RESPONSE_SCHEMA_VERSION = 1
MAX_RESPONSE_BYTES = 4096
_RESPONSE_KEYS = {
    "schema_version", "request_id", "inferences", "limitations", "remediation_codes"
}
_INFERENCE_KEYS = {"code", "evidence_refs", "confidence", "uncertainty_code"}
_INFERENCE_TEXT = {
    "ownership_review_may_be_needed": "This record may need an ownership review.",
}
_UNCERTAINTY_TEXT = {
    "synthetic_metadata_only": (
        "The input is a synthetic metadata fixture; ownership has not been independently verified."
    ),
    "owner_status_not_independently_verified": (
        "The declared owner status is not independently verified by this advisory."
    ),
}
_LIMITATION_TEXT = {
    "synthetic_fixture_only": "The input is a registered synthetic fixture, not real-world evidence.",
    "no_asset_context": "No real asset identity or asset context was supplied.",
    "no_external_validation": "No external or live-target validation was performed.",
}
_REMEDIATION_TEXT = {
    "verify_inventory_owner": "Verify the owner field against the maintained inventory.",
    "confirm_responsible_team": "Confirm the responsible team through the approved local review process.",
}
_ALLOWED_INFERENCE_CODES = frozenset(_INFERENCE_TEXT)
_ALLOWED_UNCERTAINTY_CODES = frozenset(_UNCERTAINTY_TEXT)
_ALLOWED_LIMITATION_CODES = frozenset(_LIMITATION_TEXT)
_ALLOWED_REMEDIATION_CODES = frozenset(_REMEDIATION_TEXT)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("nonfinite_json_number")


def _parse_response(payload: bytes) -> dict[str, Any]:
    if type(payload) is not bytes:
        raise ResponseError("response_type_invalid")
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ResponseError("response_too_large")
    require_clean_response_bytes(payload)
    try:
        decoded = json.loads(
            payload.decode("utf-8", errors="strict"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ResponseError("response_json_invalid") from None
    if type(decoded) is not dict:
        raise ResponseError("response_root_invalid")
    return decoded


def _validate_string_codes(value: object, allowed: frozenset[str], *, minimum: int, maximum: int) -> tuple[str, ...]:
    if type(value) is not list or not minimum <= len(value) <= maximum:
        raise ResponseError("response_code_list_invalid")
    if any(type(item) is not str or item not in allowed for item in value):
        raise ResponseError("response_code_unsupported")
    if len(set(value)) != len(value):
        raise ResponseError("response_code_duplicate")
    return tuple(value)


def validate_response(
    payload: bytes,
    *,
    request_id: str,
    fixture: SyntheticFixture,
) -> AdvisoryResult:
    decoded = _parse_response(payload)
    if decoded.keys() != _RESPONSE_KEYS:
        raise ResponseError("response_fields_invalid")
    if type(decoded["schema_version"]) is not int or decoded["schema_version"] != RESPONSE_SCHEMA_VERSION:
        raise ResponseError("response_schema_unsupported")
    if type(decoded["request_id"]) is not str or decoded["request_id"] != request_id:
        raise ResponseError("response_request_identity_mismatch")

    known_refs = {fact.evidence_ref for fact in fixture.facts}
    raw_inferences = decoded["inferences"]
    if type(raw_inferences) is not list or not 1 <= len(raw_inferences) <= 4:
        raise ResponseError("response_inferences_invalid")
    inferences: list[ProposedInference] = []
    for raw in raw_inferences:
        if type(raw) is not dict or raw.keys() != _INFERENCE_KEYS:
            raise ResponseError("response_inference_fields_invalid")
        code = raw["code"]
        if type(code) is not str or code not in _ALLOWED_INFERENCE_CODES:
            raise ResponseError("response_claim_unsupported")
        refs = raw["evidence_refs"]
        if type(refs) is not list or not 1 <= len(refs) <= 8:
            raise ResponseError("response_evidence_refs_invalid")
        if any(type(ref) is not str or ref not in known_refs for ref in refs):
            raise ResponseError("response_evidence_ref_unknown")
        if len(set(refs)) != len(refs):
            raise ResponseError("response_evidence_ref_duplicate")
        confidence = raw["confidence"]
        if type(confidence) is int:
            confidence_valid = confidence in (0, 1)
        elif type(confidence) is float:
            confidence_valid = math.isfinite(confidence) and 0.0 <= confidence <= 1.0
        else:
            confidence_valid = False
        if not confidence_valid:
            raise ResponseError("response_confidence_invalid")
        uncertainty_code = raw["uncertainty_code"]
        if (type(uncertainty_code) is not str
                or uncertainty_code not in _ALLOWED_UNCERTAINTY_CODES):
            raise ResponseError("response_uncertainty_invalid")
        inferences.append(ProposedInference(
            code=code,
            statement=_INFERENCE_TEXT[code],
            evidence_refs=tuple(refs),
            confidence=float(confidence),
            uncertainty=_UNCERTAINTY_TEXT[uncertainty_code],
        ))

    limitation_codes = _validate_string_codes(
        decoded["limitations"], _ALLOWED_LIMITATION_CODES, minimum=1, maximum=3
    )
    if "synthetic_fixture_only" not in limitation_codes:
        raise ResponseError("response_synthetic_limitation_missing")
    remediation_codes = _validate_string_codes(
        decoded["remediation_codes"], _ALLOWED_REMEDIATION_CODES, minimum=1, maximum=2
    )

    identity = derive_identity(
        fixture_id=fixture.fixture_id,
        fixture_sha256=fixture.sha256,
        evidence_ref=fixture.facts[0].evidence_ref,
    )
    supplied_facts = tuple(
        SuppliedFact(
            evidence_ref=fact.evidence_ref,
            statement=(
                "Declared owner status is missing."
                if fact.fact_type == "declared_owner_status" and fact.value == "missing"
                else "Declared owner status is recorded but not independently verified."
            ),
        )
        for fact in fixture.facts
    )
    return AdvisoryResult(
        request_id=request_id,
        supplied_facts=supplied_facts,
        proposed_inferences=tuple(inferences),
        limitations=tuple(_LIMITATION_TEXT[code] for code in limitation_codes),
        defensive_remediation=tuple(_REMEDIATION_TEXT[code] for code in remediation_codes),
        # This is an application-owned policy value, never read from the response.
        human_review_required=True,
        finding_id=identity.finding_id,
        observation_id=identity.observation_id,
        deduplication_status=identity.deduplication_status,
        deduplication_uncertainty=identity.uncertainty,
        provenance=AdvisoryProvenance(
            fixture_id=fixture.fixture_id,
            fixture_version=fixture.version,
            fixture_sha256=fixture.sha256,
            request_schema_version=1,
            response_schema_version=RESPONSE_SCHEMA_VERSION,
            transport="offline_fake",
        ),
    )
