"""Immutable typed values exchanged inside the offline advisory boundary."""

from dataclasses import dataclass
from typing import Literal

TerminalStatus = Literal[
    "completed",
    "invalid_request",
    "invalid_fixture",
    "secret_rejected",
    "request_too_large",
    "duplicate_request",
    "request_identity_conflict",
    "transport_timeout",
    "transport_failure",
    "invalid_response",
]


@dataclass(frozen=True, slots=True)
class EvidenceFact:
    evidence_ref: str
    fact_type: Literal["declared_owner_status"]
    value: Literal["missing", "listed", "unknown"]


@dataclass(frozen=True, slots=True)
class SyntheticFixture:
    fixture_id: str
    version: int
    sha256: str
    facts: tuple[EvidenceFact, ...]


@dataclass(frozen=True, slots=True)
class RequestProjection:
    schema_version: int
    request_id: str
    fixture_id: str
    fixture_version: int
    fixture_sha256: str
    facts: tuple[EvidenceFact, ...]


@dataclass(frozen=True, slots=True)
class SuppliedFact:
    evidence_ref: str
    statement: str


@dataclass(frozen=True, slots=True)
class ProposedInference:
    code: str
    statement: str
    evidence_refs: tuple[str, ...]
    confidence: float
    uncertainty: str


@dataclass(frozen=True, slots=True)
class AdvisoryProvenance:
    fixture_id: str
    fixture_version: int
    fixture_sha256: str
    request_schema_version: int
    response_schema_version: int
    transport: Literal["offline_fake"]


@dataclass(frozen=True, slots=True)
class AdvisoryResult:
    request_id: str
    supplied_facts: tuple[SuppliedFact, ...]
    proposed_inferences: tuple[ProposedInference, ...]
    limitations: tuple[str, ...]
    defensive_remediation: tuple[str, ...]
    human_review_required: bool
    finding_id: str | None
    observation_id: str | None
    deduplication_status: Literal["not_attempted", "uncertain"]
    deduplication_uncertainty: str
    provenance: AdvisoryProvenance


@dataclass(frozen=True, slots=True)
class AdvisoryOutcome:
    status: TerminalStatus
    result: AdvisoryResult | None = None
    detail_code: str | None = None
    request_bytes: int = 0
    response_bytes: int = 0
    transport_attempts: int = 0
