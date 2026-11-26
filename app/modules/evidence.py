"""Validate and normalize operator-supplied local inventory evidence."""
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.models import NormalizedEvidence
from app.security.redaction import redact_evidence


class LocalEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    observation: str = Field(min_length=1, max_length=4096)
    owner_status: Literal["listed", "missing", "unknown"]


def normalize(data: object) -> NormalizedEvidence:
    evidence = LocalEvidence.model_validate(data)
    observation = redact_evidence(evidence.observation).strip()
    if not observation:
        raise ValueError("Empty sanitized observation")
    return {
        "observation": observation,
        "owner_status": evidence.owner_status,
        "source": "operator_local",
        "processed_at": datetime.now(UTC).isoformat(),
        "confidence": "unverified",
    }
