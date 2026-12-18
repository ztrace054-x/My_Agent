"""Request-local observations. No prompts, response text, headers or exceptions."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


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

    def observe(self, packet):
        usage = packet.get("usage")
        if not isinstance(usage, dict):
            return
        details = usage.get("completion_tokens_details")
        values = {key: usage.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens",
                                                  "cached_input_tokens", "cache_creation_input_tokens")}
        if isinstance(prompt_details := usage.get("prompt_tokens_details"), dict):
            values["cached_input_tokens"] = prompt_details.get("cached_tokens")
        if isinstance(details, dict):
            values["thinking_tokens"] = details.get("reasoning_tokens")
        for key, value in values.items():
            if type(value) is int and 0 <= value < 2**63:
                self.tokens[key] = value
