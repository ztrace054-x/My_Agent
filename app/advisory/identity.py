"""Separate stable finding identity from immutable observation occurrence."""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class IdentityResult:
    finding_id: str | None
    observation_id: str | None
    deduplication_status: Literal["not_attempted", "uncertain"]
    uncertainty: str


def _canonical_digest(value: dict[str, str | int]) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def derive_identity(*, fixture_id: str, fixture_sha256: str, evidence_ref: str) -> IdentityResult:
    """Derive identities without merging or discarding any source observation."""
    try:
        finding_id = _canonical_digest({
            "identity_version": 1,
            "finding_kind": "ownership_metadata_missing",
        })
        observation_id = _canonical_digest({
            "identity_version": 1,
            "fixture_id": fixture_id,
            "fixture_sha256": fixture_sha256,
            "evidence_ref": evidence_ref,
        })
    except Exception:  # noqa: BLE001 - identity failure must preserve evidence and uncertainty.
        return IdentityResult(
            finding_id=None,
            observation_id=None,
            deduplication_status="uncertain",
            uncertainty=(
                "Identity derivation failed. No observations were merged or discarded; "
                "source evidence must remain separate pending human review."
            ),
        )
    return IdentityResult(
        finding_id=finding_id,
        observation_id=observation_id,
        deduplication_status="not_attempted",
        uncertainty=(
            "Cross-observation deduplication is not performed in this milestone. "
            "The finding key and source occurrence identity are separate."
        ),
    )
