"""Data shared by the CLI and the graph."""
from typing import Literal, NotRequired, TypedDict


class NormalizedEvidence(TypedDict):
    observation: str
    owner_status: Literal["listed", "missing", "unknown"]
    source: Literal["operator_local"]
    processed_at: str
    confidence: Literal["unverified"]


class ReviewInput(TypedDict):
    asset_id: str
    observation: str
    evidence: NotRequired[NormalizedEvidence]


class Approval(TypedDict):
    accepted: bool
    reviewer: str
    recorded_at: str


class ReviewState(ReviewInput, total=False):
    status: str
    scope_decision: dict[str, bool | str | int]
    approval: Approval
    draft: str
