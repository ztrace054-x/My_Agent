"""Request-local observations. No prompts, response text, headers or exceptions."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4


_ENDPOINTS = frozenset({"/chat/completions", "/responses", "/messages"})
_COUNTS = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_input_tokens",
           "cache_creation_input_tokens", "thinking_tokens")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _count(value):
    return type(value) is int and 0 <= value < 2**63


def _counts(values):
    """Return reported counts, or None for malformed/contradictory receipts."""
    if not isinstance(values, dict):
        return None
    found = {key: values[key] for key in _COUNTS if values.get(key) is not None}
    if any(not _count(value) for value in found.values()):
        return None

    prompt = found.get("prompt_tokens")
    completion = found.get("completion_tokens")
    total = found.get("total_tokens")
    if total is not None:
        if any(value is not None and value > total for value in (prompt, completion)):
            return None
        if prompt is not None and completion is not None and prompt + completion != total:
            return None
    cached = found.get("cached_input_tokens", 0)
    cache_write = found.get("cache_creation_input_tokens", 0)
    thinking = found.get("thinking_tokens", 0)
    if prompt is not None and cached + cache_write > prompt:
        return None
    if completion is not None and thinking > completion:
        return None
    return found


@dataclass
class Attempt:
    id: str = field(default_factory=lambda: str(uuid4()))
    started: str = field(default_factory=utc)
    clock: float = field(default_factory=monotonic)
    first_ms: float | None = None
    provider_ms: float | None = None
    finished: str | None = None
    context_messages: int = 0
    context_chars: int = 0
    tokens: dict = field(default_factory=dict)
    category: str = "conversation"
    success: bool = False
    tool_count: int = 0
    reservation: int | None = None
    endpoint: str | None = None
    request_bytes: int | None = None
    _usage_invalid: bool = field(default=False, init=False, repr=False)

    def wire_metadata(self):
        endpoint = self.endpoint if isinstance(self.endpoint, str) and self.endpoint in _ENDPOINTS else None
        request_bytes = self.request_bytes if type(self.request_bytes) is int and 0 < self.request_bytes < 2**63 else None
        return endpoint, request_bytes

    def reported_tokens(self):
        return {} if self._usage_invalid else (_counts(self.tokens) or {})

    def observe(self, packet):
        usage = packet.get("usage")
        if self._usage_invalid or usage is None:
            return
        if not isinstance(usage, dict):
            self._usage_invalid = bool(self.tokens)
            self.tokens.clear()
            return
        values = {key: usage[key] for key in _COUNTS if usage.get(key) is not None}
        for group, names in (
            ("prompt_tokens_details", (("cached_tokens", "cached_input_tokens"),
                                       ("cache_write_tokens", "cache_creation_input_tokens"))),
            ("completion_tokens_details", (("reasoning_tokens", "thinking_tokens"),)),
        ):
            details = usage.get(group)
            if details is None:
                continue
            if not isinstance(details, dict):
                self._usage_invalid = bool(self.tokens)
                self.tokens.clear()
                return
            for source, target in names:
                new = details.get(source)
                if new is not None:
                    if target in values and values[target] != new:
                        self._usage_invalid = True
                        self.tokens.clear()
                        return
                    # Unlike True == 1, both wire values must be real counts.
                    if target not in values or _count(values[target]):
                        values[target] = new
        if any(not _count(value) for value in values.values()):
            # Preserve compatibility with early non-authoritative usage frames,
            # but do not present stale app metrics after a malformed trailer.
            self._usage_invalid = bool(self.tokens)
            self.tokens.clear()
            return
        combined = _counts({**self.tokens, **values})
        if combined is None:
            self._usage_invalid = True
            self.tokens.clear()
        else:
            self.tokens = combined


# USD per million tokens, in hundredths of a dollar. Standard text only.
# https://developers.openai.com/api/docs/pricing
PRICE_VERSION = "openai-standard-text-2026-12-18"
# short: input, cached, output. long: input, output (reservation only).
RATES = {"gpt-6-luna": (10, 1, 50, 20, 75), "gpt-6.1-terra": (100, 5, 500, 200, 750)}


def estimate_nano_usd(model, tokens):
    counts = _counts(tokens)
    if model not in RATES or not counts or not all(key in counts for key in (
            "prompt_tokens", "cached_input_tokens", "completion_tokens")):
        return None
    prompt, cached = counts["prompt_tokens"], counts["cached_input_tokens"]
    if prompt > 272000 or counts.get("cache_creation_input_tokens"):
        return None
    standard, discounted, output = RATES[model][:3]
    return 10 * ((prompt - cached) * standard + cached * discounted + counts["completion_tokens"] * output)


def spend_reservation(model, output_limit):
    # Conservative scenario: bill the entire context window as uncached
    # long-context input, plus the full completion allowance.
    if model not in RATES or type(output_limit) is not int or not 1 <= output_limit <= 128000:
        return None
    prompt, output = RATES[model][-2:]
    return 10 * (1_050_000 * prompt + output_limit * output)
