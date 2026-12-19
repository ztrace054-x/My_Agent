"""Offline paid-profile checks. No credential output, network, selection or state changes."""
import json
import os
import re

from .openai_capabilities import CHAT, MODELS, RESPONSES
from .providers import Config, OpenAI
from .routing import load_profiles
from .usage import PRICE_VERSION, spend_reservation


def inspect_profile():
    def setting(name, default=""):
        return os.getenv("SORA_OPENAI_" + name, default)

    issues = []
    key = os.getenv("OPENAI_API_KEY", "")
    model = setting("MODEL")
    endpoint = setting("ENDPOINT", CHAT)
    wire = MODELS.get(model)
    paid = setting("PAID_CONFIRMED") == "yes"
    result = dict(credential_present=bool(key), paid_confirmed=paid, probed=False,
                  model=model if wire and key != model else None,
                  endpoint=endpoint if endpoint in (CHAT, RESPONSES) else None,
                  pricing_snapshot=PRICE_VERSION, issues=issues)
    if not paid or setting("FREE_CONFIRMED") == "yes":
        issues.append("Paid use requires explicit PAID_CONFIRMED=yes and no free confirmation.")
    if not key or key == model or len(key) > 1024 or any(not 33 <= ord(c) <= 126 for c in key):
        issues.append("Check the server-side OpenAI credential.")
    if not wire:
        issues.append("Select an exact model in the local compatibility table.")
    elif wire.retired:
        issues.append("Replace the retired model.")
    if (not result["endpoint"] or setting("CHAT_SCHEMA", "developer") != "developer"
            or wire and not wire.retired and not (wire.chat if endpoint == CHAT else wire.responses)):
        issues.append("Select a supported endpoint with the developer schema.")
    flags = ("MEAN_TOOL", "CALCULATOR_TOOL", "MEAN_ROUNDTRIP", "CALCULATOR_ROUNDTRIP", "CHAT_ROUNDTRIP")
    if any(setting(flag) not in ("", "no", "yes") for flag in flags):
        issues.append("Use yes or no for each tool and continuation switch.")
    try:
        profiles = load_profiles()
    except ValueError:
        issues.append("Check SORA_MODEL_PROFILES capabilities, call, context, turn and output limits.")
    try:
        provider = OpenAI(Config.load().timeout)
    except ValueError:
        if not issues:
            issues.append("Check provider settings including timeout and daily and monthly request limits.")
    if issues:
        return result | {"ready": False}

    profile = profiles.get(("OpenAI", model), provider.default_profile)
    daily, monthly = provider.paid_caps
    structured = "structured" in profile.capabilities
    tools = []
    confirmations = []
    for name, enabled, follow in (("calculator", provider.native_calculator, provider.native_roundtrip),
                                  ("mean", provider.native_mean, provider.mean_roundtrip)):
        if enabled and structured:
            tools.append(name)
        elif setting(name.upper() + "_TOOL") == "yes":
            issues.append(f"Check {name} endpoint support and structured capability.")
        if follow and structured and profile.calls >= 2:
            confirmations.append(name)
        elif setting(name.upper() + "_ROUNDTRIP") == "yes":
            issues.append(f"Check {name} enablement, endpoint continuation switch and two-call profile.")
    if confirmations and daily < 2:
        issues.append("Two requests are required for confirmation. Disable continuation for a one-request budget.")
    ordinary = spend_reservation(model, profile.output_tokens)
    tool = spend_reservation(model, min(256, profile.output_tokens))
    limit = setting("TURN_NANO_USD", None)
    if limit is not None and (not re.fullmatch(r"[1-9][0-9]{0,17}", limit)
                              or int(limit) < max(ordinary, tool * (2 if confirmations else 1))):
        issues.append("Check the positive TURN_NANO_USD cap against the requested reservations.")
    return result | dict(ready=not issues, requests_per_day=daily, requests_per_month=monthly,
                         output_tokens=profile.output_tokens, calls_per_turn=profile.calls,
                         ordinary_reservation_nano_usd=ordinary, tool_request_reservation_nano_usd=tool,
                         tools=tools, confirmations=confirmations)


if __name__ == "__main__":
    report = inspect_profile()
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["ready"] else 1)
