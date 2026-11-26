"""Versioned local scope policy and deterministic asset decisions."""
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from app.core.config import read_json
from app.security.scope import ScopeValidator, valid_asset_id


class ScopePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, revalidate_instances="always")

    version: int
    allowed_assets: tuple[str, ...]
    excluded_assets: tuple[str, ...] = ()

    @field_validator("version")
    @classmethod
    def supported_version(cls, version: int) -> int:
        if version != 1:
            raise ValueError("Unsupported scope policy version")
        return version

    @field_validator("allowed_assets", "excluded_assets", mode="before")
    @classmethod
    def exact_assets(cls, value: object) -> tuple[str, ...]:
        return ScopeValidator.validate_assets(value)

    @field_validator("allowed_assets")
    @classmethod
    def nonempty_allowlist(cls, assets: tuple[str, ...]) -> tuple[str, ...]:
        if not assets:
            raise ValueError("Scope allowlist must be a nonempty list")
        return assets


class ScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    asset_id: object


DecisionReason = Literal["allowed", "invalid_asset_id", "excluded_asset", "unknown_asset"]


class ScopeDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason_code: DecisionReason
    policy_version: int


class ScopePolicyLoader:
    @staticmethod
    def load(path: Path) -> ScopePolicy:
        return ScopePolicyLoader.validate(read_json(path))

    @staticmethod
    def validate(data: object) -> ScopePolicy:
        if isinstance(data, dict) and data.keys() == {"allowed_assets"}:
            data = {"version": 1, **data}
        try:
            return ScopePolicy.model_validate(data)
        except ValidationError:
            raise ValueError("Invalid scope configuration") from None


class ScopeDecisionEngine:
    def __init__(self, policy: ScopePolicy):
        validated = ScopePolicyLoader.validate(policy)
        self._version = validated.version
        self._allowed = frozenset(validated.allowed_assets)
        self._excluded = frozenset(validated.excluded_assets)

    def decide(self, request: ScopeRequest) -> ScopeDecision:
        reason: DecisionReason
        asset = request.asset_id
        if not valid_asset_id(asset):
            reason = "invalid_asset_id"
        elif asset in self._excluded:
            reason = "excluded_asset"
        elif asset in self._allowed:
            reason = "allowed"
        else:
            reason = "unknown_asset"
        return ScopeDecision(allowed=reason == "allowed", reason_code=reason, policy_version=self._version)
