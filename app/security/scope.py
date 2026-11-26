"""Validate exact local asset identifiers against a nonempty allowlist."""
import re

ASSET_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def valid_asset_id(value: object) -> bool:
    return isinstance(value, str) and ASSET_ID.fullmatch(value) is not None


def parse_allowlist(data: object) -> frozenset[str]:
    if not isinstance(data, dict) or data.keys() != {"allowed_assets"}:
        raise ValueError("Invalid scope configuration")
    assets = data["allowed_assets"]
    if not isinstance(assets, list) or not assets:
        raise ValueError("Scope allowlist must be a nonempty list")
    if not all(valid_asset_id(asset) for asset in assets):
        raise ValueError("Scope allowlist contains an invalid asset ID")
    return frozenset(assets)


class ScopeValidator:
    """Apply the shared asset identifier rule to policies and requests."""

    @staticmethod
    def validate_assets(value: object) -> tuple[str, ...]:
        if not isinstance(value, (list, tuple)) or not all(valid_asset_id(item) for item in value):
            raise ValueError("Invalid scope asset list")
        return tuple(value)
