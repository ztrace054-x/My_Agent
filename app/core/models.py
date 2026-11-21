"""Data shared by the CLI and the graph."""
from typing import TypedDict


class ReviewInput(TypedDict):
    asset_id: str
    observation: str


class Approval(TypedDict):
    accepted: bool
    reviewer: str
    recorded_at: str


class ReviewState(ReviewInput, total=False):
    status: str
    scope_decision: dict[str, bool | str | int]
    approval: Approval
    draft: str
