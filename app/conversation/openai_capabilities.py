"""Documented OpenAI wire capabilities, separate from account entitlement."""
from dataclasses import dataclass
from types import MappingProxyType

CHAT, RESPONSES = "chat/completions", "responses"


@dataclass(frozen=True, slots=True)
class OpenAIModel:
    chat: bool
    responses: bool
    chat_tools: str | None = None
    responses_tools: bool = False
    structured_output: bool = False
    retired: bool = False


# Exact IDs and the documented retired snapshots only, not prefix guesses.
# https://developers.openai.com/api/docs/deprecations
# https://developers.openai.com/api/docs/models/gpt-6-luna
# https://developers.openai.com/api/docs/models/gpt-6.1-terra
_RETIRED = OpenAIModel(False, False, retired=True)
MODELS = MappingProxyType({
    "gpt-5-nano": _RETIRED,
    "gpt-5-nano-2025-08-07": _RETIRED,
    "gpt-4.1-nano": _RETIRED,
    "gpt-4.1-nano-2025-04-14": _RETIRED,
    "gpt-6-luna": OpenAIModel(True, True, "none", True, True),
    "gpt-6.1-terra": OpenAIModel(True, True, None, True, True),
})

# Only exact documented machine categories; raw error text is not trusted.
# https://developers.openai.com/api/docs/guides/error-codes
QUOTA_CODES = frozenset({
    "credit_balance_exhausted", "organization_spend_limit_exceeded", "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded", "insufficient_quota",
})
RATE_CODES = frozenset({"rate_limit_exceeded", "slow_down"})
