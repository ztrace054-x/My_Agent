# ORBIT II | Local arithmetic and isolated OpenAI tool verification

For ordinary arithmetic, use `/calc (12 + 6) / 3`, “Calculate 12 plus 6”, or
“হিসাব করো ১২ + ৬”. SORA produces an exact local result for the supported
bounded arithmetic grammar (+, −, ×, ÷, parentheses and decimal literals;
nonterminating values remain fractions). The UI does not ask for cloud
consent for a verified local-only turn, even when a paid provider is active.
This branch never creates a provider attempt and works in Offline mode.
An explicit malformed calculation returns a local error. A compound prompt
does not get local-only authority. The server, not the preview, owns that
decision and rejects a mismatch before reserving a turn. Request IDs
deduplicate retries and cannot relabel an existing provider result as local.

## Optional OpenAI capability test (disabled until configured)

The local calculator is cheaper and more reliable for actual arithmetic.
The optional `/verify-calc 12 + 6` path is for a separately approved
**provider protocol acceptance test**. By default it is disabled.
It requires paid OpenAI, the developer Chat Completions schema, an enabled
structured capability in the exact model profile, the same explicit
provider/model consent as a paid turn, and
`SORA_OPENAI_CALCULATOR_TOOL=yes` in the private server process environment.
A configured flag is not evidence the selected live model supports native
function calling; check the [official Function calling guide](https://developers.openai.com/api/docs/guides/function-calling)
and choose a compatible exact model. Some models support native tools only
via the Responses API; ORBIT II does not migrate those models. Do not
automatically change the model, provider, or schema if a call fails.

For this optional probe, the provider receives one compact instruction and
a strict, non-parallel schema for one `calculate` request, with a closed
enum containing the owner's normalized expression exactly once. It does not
receive history, Memory, Knowledge Base data, general tool discovery or file
paths. A 256-token output ceiling (or the owner's lower model profile limit)
and one pre-transport paid reservation apply. SORA consumes only the exact
matching single tool call, complete terminal SSE and usage when available.
It calculates locally and shows a labeled verified result, with no second
provider dispatch. Malformed, mismatched, unknown, duplicate, truncated, or
cancelled responses do not trigger any other operation. The existing paid
usage record carries the local `openai calculator` task category and outcome.

No first paid test, merge, installation or startup change is authorized by
this document. For future owner-approved activation, follow [safe key and
budget setup](SORA_PAID_PROVIDER_ACTIVATION.md) in a fresh loopback test
instance. First verify the plain text connection separately. Only then
consider one synthetic calculator probe and compare its local receipt with
the account console. Local request/output limits are not dollar ceilings.
Disable the tool flag to keep ordinary OpenAI chat without native calculator
testing. Local arithmetic still works. Anthropic, Gemini and Groq native tools,
arbitrary commands, workspace writes, and active external testing are not
added by this release.
