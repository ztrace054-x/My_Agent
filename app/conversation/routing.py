"""Read-only provider advice and local per-turn budgets. No provider discovery calls."""
from dataclasses import dataclass
import json
import os
import re

from .calculator import local_calculation
from .task_language import fold_intent

CAPABILITIES = {"chat", "structured", "grounded"}
VISION_CAPABILITY = "vision"
CLOUD_PROVIDERS = frozenset({"Gemini", "GroqCloud", "OpenAI", "Anthropic"})
LOCAL_REPLIES = {
    "thanks": "You're welcome.",
    "thank you": "You're welcome.",
    "ধন্যবাদ": "You're welcome.",
}


def local_reply(query):
    normalized = fold_intent(query).rstrip(".!।")
    if normalized.rstrip("?") in {"who are you", "what is your name", "who created you"}:
        return "I'm SORA, Saad’s personal engineering assistant. Saad created me."
    return LOCAL_REPLIES.get(normalized) or local_calculation(query)


@dataclass(frozen=True)
class Profile:
    capabilities: frozenset[str]
    context_bytes: int
    output_tokens: int
    turn_bytes: int
    calls: int
    priority: int


def load_profiles():
    raw = os.getenv("SORA_MODEL_PROFILES", "[]")
    try:
        rows = json.loads(raw) if len(raw) <= 8192 else None
        if type(rows) is not list or len(rows) > 16:
            raise ValueError
        result = {}
        for row in rows:
            if type(row) is not dict or row.keys() != {
                "provider", "model", "capabilities", "context_bytes", "output_tokens",
                "turn_bytes", "calls", "priority",
            }:
                raise ValueError
            provider, model, caps = row["provider"], row["model"], row["capabilities"]
            allowed = CAPABILITIES | {VISION_CAPABILITY} if provider == "OpenAI" else CAPABILITIES
            if (type(provider) is not str or provider not in CLOUD_PROVIDERS
                    or type(model) is not str or not re.fullmatch(r"[\w./:-]{1,160}", model, re.ASCII)
                    or (provider, model) in result
                    or type(caps) is not list or not 1 <= len(caps) <= len(allowed)
                    or any(type(cap) is not str or cap not in allowed for cap in caps)
                    or len(set(caps)) != len(caps)):
                raise ValueError
            limits = (("context_bytes", 1024, 131072), ("output_tokens", 128, 16384),
                      ("turn_bytes", 1024, 262144), ("calls", 1, 2), ("priority", 0, 100))
            if any(type(row[key]) is not int or not low <= row[key] <= high for key, low, high in limits):
                raise ValueError
            if row["turn_bytes"] < row["context_bytes"]:
                raise ValueError
            result[provider, model] = Profile(frozenset(caps), *(row[key] for key, *_ in limits))
        return result
    except (ValueError, RecursionError):
        raise ValueError("invalid_model_profiles") from None


def requirements(plan, query, research_calls):
    if (local_reply(query) is not None or plan.kind in {"clarify", "clarify-skill"}
            or query in {"/kb", "/research", "/skill"}):
        return "local", (), 0
    if plan.kind == "deep-research":
        return "multi-stage", ("structured", "grounded"), research_calls
    if plan.kind == "approved-skill":
        # A preview cannot inspect a local grant or its evidence.
        return "conditional", ("structured", "grounded"), 1
    if plan.kind in {"knowledge", "defensive-advisory"}:
        return "grounded", ("grounded",), 1
    if plan.kind != "direct":
        return "structured", ("structured",), 1
    return "simple", ("chat",), 1


def prompt_size(prompt):
    from .reasoning import message_bytes

    return 1 + sum(map(message_bytes, prompt.messages))


@dataclass
class TurnBudget:
    profile: Profile
    calls: int = 0
    used_bytes: int = 0

    def allows(self, size, reserved_output):
        return (self.calls < self.profile.calls
                and size <= self.profile.context_bytes
                and self.used_bytes + size <= self.profile.turn_bytes
                and (reserved_output is None or reserved_output <= self.profile.output_tokens))

    def consume(self, size):
        self.calls += 1
        self.used_bytes += size
