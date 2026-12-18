"""Fixed synthetic rate cards; prices are not claims about an actual model."""
from datetime import date
from decimal import Decimal

import pytest

from scripts.orbit_cost_estimate import PRICING, estimate

TODAY = date(2026, 12, 17)


def inputs(name):
    return ({"provider": name, "model": "fixture", "usage": {
             "prompt_tokens": 105, "completion_tokens": 30,
             "cached_input_tokens": 15, "thinking_tokens": 12,
             "cache_creation_input_tokens": 10}},
            {"provider": name, "model": "fixture", "source": PRICING[name], "currency": "USD",
             "verified_on": "2026-12-17", "usd_per_million_tokens": {
                 "input": "2.5", "output": "10", "cached_input": "0.25", "cache_creation": "3.125"}})


@pytest.mark.parametrize(("name", "expected"), [("OpenAI", "0.00052875"), ("Anthropic", "0.000535")])
def test_cost_segments_are_not_double_counted(name, expected):
    receipt, card = inputs(name)
    assert Decimal(estimate(receipt, card, today=TODAY)["estimate_usd"]) == Decimal(expected)


@pytest.mark.parametrize("case", ["no_usage", "model", "provider", "currency", "stale", "future",
                                  "source", "negative", "overlap", "missing_cache", "missing_rate",
                                  "nondecimal_rate", "bool_count"])
def test_unverified_estimate_returns_no_amount(case):
    receipt, card = inputs("Anthropic")
    usage, rates = receipt["usage"], card["usd_per_million_tokens"]
    if case == "no_usage": receipt.pop("usage")
    if case == "model": card["model"] = "other"
    if case == "provider": card["provider"] = "OpenAI"
    if case == "currency": card["currency"] = "CAD"
    if case == "stale": card["verified_on"] = "2026-11-01"
    if case == "future": card["verified_on"] = "2026-12-18"
    if case == "source": card["source"] = "https://fixture.invalid"
    if case == "negative": usage["prompt_tokens"] = -1
    if case == "overlap": usage["cached_input_tokens"] = 120
    if case == "missing_cache": usage.pop("cache_creation_input_tokens")
    if case == "missing_rate": rates.pop("output")
    if case == "nondecimal_rate": rates["input"] = "NaN"
    if case == "bool_count": usage["completion_tokens"] = True
    assert estimate(receipt, card, today=TODAY) is None
