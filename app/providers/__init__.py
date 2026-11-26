"""Local assessment provider contract and deterministic implementation."""
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.core.models import NormalizedEvidence


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True,
                              revalidate_instances="always")

    title: str = Field(min_length=1, max_length=160)
    severity: Literal["informational", "low"]
    confidence: Literal["unverified"]
    impact: str = Field(min_length=1, max_length=512)
    remediation: str = Field(min_length=1, max_length=512)


class AssessmentProvider(Protocol):
    def assess(self, evidence: NormalizedEvidence) -> Assessment: ...


class MockAssessment:
    """Classify a declared inventory condition without external access."""

    def assess(self, evidence: NormalizedEvidence) -> Assessment:
        if evidence["owner_status"] == "missing":
            return Assessment(
                title="Possible missing inventory owner",
                severity="low",
                confidence="unverified",
                impact="Unclear ownership may delay review and remediation.",
                remediation="Check the inventory and assign a responsible team if no owner is listed.",
            )
        return Assessment(
            title="Inventory ownership review",
            severity="informational",
            confidence="unverified",
            impact="The supplied metadata does not establish a security impact.",
            remediation="Confirm ownership against the maintained inventory.",
        )
