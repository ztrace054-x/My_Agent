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
  startup. OpenAI uses a bounded default profile described below. No provider
  credentials or fixture profiles are bundled.

## Optional OpenAI adapter

OpenAI is disabled by default, even if an OpenAI credential is present. For a
later owner-approved setup, enable it only after verifying no-cost API usage
for the chosen project. All three process settings are required:

| Setting | Purpose |
| --- | --- |
| `SORA_OPENAI_FREE_CONFIRMED=yes` | Explicit opt-in and owner confirmation of no-cost usage. SORA cannot verify account-wide spend or remaining credits. |
| `SORA_OPENAI_MODEL` | An exact Chat Completions model ID compatible with text streaming and developer messages. There is no default model. |
| `OPENAI_API_KEY` | Owner-managed credential supplied through the private process environment, never the browser, chat, logs, or Git. |

Restart the ordinary SORA server after configuration. Choose OpenAI manually
in the existing provider picker, or set `MY_AGENT_PROVIDER=OpenAI` to make it
the startup selection. Gemini and Groq settings remain independent. If OpenAI
is selected but incomplete or disabled, local workflows still work; SORA does
not select another provider. The supplied managed VPS preflight remains
Gemini-only. This change does not deploy or reconfigure that service.

The adapter posts only to `https://api.openai.com/v1/chat/completions` and
ignores endpoint overrides. It uses text SSE, developer messages for SORA's
system instructions, `store: false`, `max_completion_tokens`, and the final
usage chunk when available. It does not send tools, follow redirects, or
require the OpenAI SDK. `store: false` is not a claim of zero provider
retention. Review applicable OpenAI data controls before sharing context.
See the official [request](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
and [stream event](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events/)
contracts.

Without an exact OpenAI model profile, the existing budget enforces 65,536
UTF-8 message-array bytes per attempt and 131,072 per turn, up to two attempts
with no retry, and at most 2,048 completion tokens per attempt, including
reasoning tokens. The default advertises SORA's text workflows (chat,
structured, grounded) at priority 100, not a guarantee of any model's
availability or answer quality. Set an exact `SORA_MODEL_PROFILES` entry for
different local limits or recommendations. Missing usage on interrupted
streams is unknown, not zero.

### Optional image review

Vision is disabled even when OpenAI text chat works. Add `"vision"` to the
capabilities of an exact OpenAI model profile only after confirming that the
model supports [Chat Completions image input and low-detail mode](https://developers.openai.com/api/docs/guides/images-vision?api-mode=chat)
and that the approved project can use it without cost. Never add this capability
for Gemini or GroqCloud. It is not a general chat attachment or automatic routing
option. The existing free-use opt-in and explicit manual selection still apply.

The [artifact endpoint](SORA_BACKEND.md#controlled-artifact-review-owner-api)
requires new workspace-, digest-, provider- and model-bound approval on every
attempt. A provider change or budget mismatch fails before transmission.
The Base64 data URL counts against the existing message-array byte budgets.
One request is allowed, with up to 512 output tokens, an 8,000-byte result cap
and at most eight seconds of provider time. Shutdown cancels it. No retries or
fallbacks; no chat or model usage rows are written for this ephemeral review.
Offline fixtures verify the request shape and status handling, not account
quota, visual accuracy, or live provider support.

## Preview and consent

In Models, open **Provider recommendation** and enter a standalone draft.
The UI shows the input byte floor, estimated call ceiling and candidate
exclusions. The existing model picker remains the control for switching.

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

Run `python -m pytest -q tests/test_openai_provider.py` for the offline
OpenAI wire and admission contracts. It uses a scripted transport and no real
credential. Live compatibility and quota for the owner's selected model are
unverified.
