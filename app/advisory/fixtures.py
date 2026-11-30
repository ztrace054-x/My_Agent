"""Fixed registry for package-owned synthetic fixtures; no import API exists."""

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

from app.advisory.contracts import EvidenceFact, SyntheticFixture
from app.advisory.errors import FixtureError

FIXTURE_ID = "synthetic-ownership-missing-v1"
FIXTURE_VERSION = 1
FIXTURE_SHA256 = "139e614eba550f12e1a11e5bc16ed7f62b9edd9158f1039662ac95c02b379ba0"
FIXTURE_PATH = Path(__file__).with_name("fixtures") / "ownership_missing_v1.json"
MAX_FIXTURE_BYTES = 4096


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("nonfinite_json_number")


def _load_json(data: bytes) -> object:
    try:
        text = data.decode("utf-8", errors="strict")
        return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise FixtureError("fixture_invalid_json") from None


class SyntheticFixtureRegistry:
    """Load only the one fixture compiled into this package."""

    def load(self, fixture_id: str) -> SyntheticFixture:
        if type(fixture_id) is not str or fixture_id != FIXTURE_ID:
            raise FixtureError("unknown_fixture")
        try:
            raw = FIXTURE_PATH.read_bytes()
        except OSError:
            raise FixtureError("fixture_unavailable") from None
        if len(raw) > MAX_FIXTURE_BYTES:
            raise FixtureError("fixture_oversized")
        actual_digest = hashlib.sha256(raw).hexdigest()
        if not hmac.compare_digest(actual_digest, FIXTURE_SHA256):
            raise FixtureError("fixture_digest_mismatch")

        document = _load_json(raw)
        if type(document) is not dict or document.keys() != {"fixture_id", "version", "facts"}:
            raise FixtureError("fixture_schema_invalid")
        if document["fixture_id"] != FIXTURE_ID:
            raise FixtureError("fixture_identity_mismatch")
        if type(document["version"]) is not int or document["version"] != FIXTURE_VERSION:
            raise FixtureError("fixture_version_unsupported")
        facts = document["facts"]
        if type(facts) is not list or len(facts) != 1:
            raise FixtureError("fixture_facts_invalid")
        raw_fact = facts[0]
        if type(raw_fact) is not dict or raw_fact.keys() != {
            "evidence_ref", "fact_type", "value"
        }:
            raise FixtureError("fixture_fact_schema_invalid")
        if (raw_fact["evidence_ref"] != "E1"
                or raw_fact["fact_type"] != "declared_owner_status"
                or raw_fact["value"] != "missing"):
            raise FixtureError("fixture_fact_unsupported")
        fact = EvidenceFact(
            evidence_ref="E1",
            fact_type="declared_owner_status",
            value="missing",
        )
        return SyntheticFixture(
            fixture_id=FIXTURE_ID,
            version=FIXTURE_VERSION,
            sha256=actual_digest,
            facts=(fact,),
        )
