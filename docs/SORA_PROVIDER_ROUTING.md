# Provider recommendations and budgets

SORA keeps the owner’s manual selection. A recommendation is a local preview,
not a switch, a connectivity check, or approval to send a prompt. No fallback
or automatic retry is introduced.

## Owner configuration

Set `SORA_MODEL_PROFILES` to a JSON array in the process environment and
restart. The default is an empty array. Each profile applies only to an exact
configured provider and model. This example gives an owner-selected local
budget; the numbers do **not** describe Gemini’s published limits or free tier.

```json
[
  {
    "provider": "Gemini",
    "model": "gemini-2.5-flash",
    "capabilities": ["chat", "structured", "grounded"],
    "context_bytes": 16000,
    "output_tokens": 2048,
    "turn_bytes": 32000,
    "calls": 2,
    "priority": 10
  }
]
```

- `capabilities`: owner-declared suitability for ordinary chat, structured
  reasoning, and evidence-grounded responses. These tags are not authorization
  or proof of quality. `priority` is 0–100 (lower first); ties favor the active
  profile. Profiles cannot set URLs, credentials, or provider options.
- `context_bytes`: compact UTF-8 JSON message-array ceiling per attempt
  (1,024–131,072). `turn_bytes`: aggregate message-array ceiling per turn
  (at least `context_bytes`, at most 262,144). The existing prompt/research caps
  still apply. Requests that do not fit are stopped rather than silently
  stripping essential context.
- `output_tokens`: 128–16,384, passed to the adapter for ordinary turns;
  an established workflow’s output budget must already fit. `calls`: one or
  two, counting attempts with no retry. Two-stage research will not spend on
  planning when configured for only one call. To intentionally use the existing
  single-step research path, the owner can set `SORA_RESEARCH_MAX_STEPS=1`.
- Missing profiles mean no recommendation for that model; they do not disable
  manual use or change its existing limits. Invalid profile metadata fails
  startup. No provider credentials or fixture profiles are bundled.

## Preview and consent

Use the authenticated owner API `POST /api/v1/provider/recommend`, with
the normal session, Origin and `X-MY-Agent` checks. Example body:

```json
{"text":"Compare the documented retention policies","context_bytes":9000,"output_tokens":1024}
```

The response describes complexity, capability needs, an upper bound on model
calls, the current selection, and reasons each candidate was excluded. Preview
classifies a standalone request without opening the conversation, Memory, RAG,
or evidence. With no supplied `context_bytes`, it reports only a byte floor
based on the current input. `output_tokens` describes the requested preview
size (default 512), not an override to the real workflow; actual prompt size
and workflow allowances are checked again before each provider attempt.
A missing or ambiguous input can be handled locally; grounded requests may
also need no model if no eligible evidence is found. Standalone “thanks,”
“thank you,” and “ধন্যবাদ” get a deterministic acknowledgement.

Changing providers still requires the existing authenticated manual selection.
Each cloud turn also requires both `approved_context: true` and
`approved_provider` naming the selected provider. In-flight turns stay pinned
to the approved selection. The custom UI already supplies both fields.

## Quota and verification limits

Configuration means *configured, unprobed*, not live availability. The router
uses existing local auth cooldown and Groq quota-stop signals, plus a brief
local cooldown after rate-limit responses. For a budgeted Groq turn, the
adapter rechecks recent quota headers (at most 30 seconds old) under its existing
lock before sending. The estimate uses prompt bytes plus reserved output as a
conservative token proxy. It can overestimate and cannot guarantee provider
tokenization, account-wide spend, or context-window fit. Missing and stale
headers are not treated as known capacity; actual errors still stop the turn.
Existing attempt telemetry remains the source for observed token usage.

Run `python -m pytest -q tests/test_provider_routing.py` offline. The labeled
English/Bengali fixture compares fixed manual selection (2/12 expected choices)
with metadata-based recommendation (12/12). Two standalone acknowledgements
go from two scripted calls to zero. Tests cover unknown/stale quota,
exact-provider consent, per-call and total byte limits, oversize output, and
call limits. This measures deterministic policy fit, not model quality, real
quota, cost, or production behavior.
