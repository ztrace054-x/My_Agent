"""Estimate text API cost from an exact-model owner-supplied rate card and usage.

Does not read credentials, connect to an API, infer prices, or quote actual billing.
"""
import argparse
from datetime import date
from decimal import Decimal
import json
import re
from pathlib import Path

from app.core.config import reject_constant, unique_object

PRICING = {
    "OpenAI": "https://openai.com/api/pricing/",
    "Anthropic": "https://platform.claude.com/docs/en/about-claude/pricing",
}


def estimate(receipt, card, *, today):
    if any(not isinstance(item, dict) for item in (receipt, card)):
        return None
    provider = receipt.get("provider")
    model = receipt.get("model")
    if (not isinstance(provider, str) or provider not in PRICING or not isinstance(model, str) or not model
            or (provider, model) != (card.get("provider"), card.get("model"))
            or card.get("source") != PRICING[provider] or card.get("currency") != "USD"):
        return None
    try:
        dated = date.fromisoformat(card["verified_on"])
    except (KeyError, ValueError, TypeError):
        return None
    if not 0 <= (today - dated).days <= 30:
        return None
    usage, rates = receipt.get("usage"), card.get("usd_per_million_tokens")
    if not isinstance(usage, dict) or not isinstance(rates, dict):
        return None
    modern_openai = provider == "OpenAI" and model in {"gpt-6-luna", "gpt-6.1-terra"}
    if modern_openai and (card.get("pricing_class") != "standard_short"
                          or receipt.get("pricing_class") != "standard_short"):
        return None
    fields = ["prompt_tokens", "completion_tokens", "cached_input_tokens"]
    if provider == "Anthropic" or modern_openai:
        fields.append("cache_creation_input_tokens")
    counts = [usage.get(field) for field in fields]
    if any(type(n) is not int or not 0 <= n < 2**61 for n in counts):
        return None
    included_input, output, cache_read, *creation = counts
    cache_write = creation[0] if creation else 0
    plain = included_input - cache_read - cache_write
    if plain < 0 or modern_openai and included_input > 272000:
        return None
    charged = {"input": plain, "output": output, "cached_input": cache_read}
    if provider == "Anthropic" or modern_openai:
        charged["cache_creation"] = cache_write
    total = Decimal(0)
    for field, tokens in charged.items():
        if not tokens:
            continue
        rate = rates.get(field)
        if not isinstance(rate, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,8})?", rate):
            return None
        total += Decimal(rate) * tokens / 1000000
    return {"provider": provider, "model": model, "estimate_usd": format(total, "f"),
            "pricing_source": PRICING[provider], "price_verified_on": dated.isoformat(),
            "limitation": "Standard text token estimate, not provider billing or a guaranteed ceiling."}


def read_json(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Input exceeds 16 KiB")
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("receipt")
    args.add_argument("rate_card")
    opts = args.parse_args()
    try:
        from datetime import datetime, timezone
        result = estimate(read_json(opts.receipt), read_json(opts.rate_card), today=datetime.now(timezone.utc).date())
    except (OSError, ValueError, RecursionError):
        result = None
    print(json.dumps(result if result is not None else {"estimate_usd": None, "reason": "unverified_pricing_or_usage"}))


if __name__ == "__main__":
    main()
