# ORBIT: controlled paid provider activation

This is a future owner procedure, not an installation or an instruction to
run a connection test now. API projects, access, model compatibility,
provider retention and bills must be verified by the owner. The managed VPS
preflight and Gemini-specific launcher are intentionally unchanged.

## Shared preparation

Use separate, disposable synthetic state on loopback for the first test. Do
not repoint a production launcher or reuse its database without owner approval.
Run the normal Python 3.12 conversation server from a verified release
([local setup](HANDOFF.md#run-locally)). Treat credentials as server-only:
the owner loads the key through the process's private environment or approved
secret manager. Never type a real key into chat, put it into a command saved
in shell history, enable shell tracing, or copy it into a repo, browser,
screenshot or recovery archive. Keep any owner-only secret file at mode 0600
and outside the repository and backup exports. Shell-export syntax and
systemd EnvironmentFile syntax are not interchangeable.

Before committing funds, use a dedicated restricted project/key, verify
pricing and account/provider spend controls in the console, and account for
any other applications sharing that key. If the purchase or project terms
are uncertain, wait. Product subscriptions and API usage are separate.

## OpenAI

- Official paths: [API quickstart](https://developers.openai.com/api/docs/quickstart),
  [models](https://developers.openai.com/api/docs/models), [Chat Completions
  request](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create),
  [streaming](https://developers.openai.com/api/reference/resources/chat/subresources/completions/streaming-events),
  [account](https://platform.openai.com/), [pricing](https://openai.com/api/pricing/).
- Configure `OPENAI_API_KEY`, a documented exact `SORA_OPENAI_MODEL`,
  `SORA_OPENAI_PAID_CONFIRMED=yes`, and integer
  `SORA_OPENAI_REQUESTS_PER_DAY` and `SORA_OPENAI_REQUESTS_PER_MONTH`.
  Remove `SORA_OPENAI_FREE_CONFIRMED` for paid use; both yes flags conflict.
- Default `SORA_OPENAI_CHAT_SCHEMA=developer` requires `developer` roles,
  `max_completion_tokens`, streaming usage options and `store:false`.
  Choose `legacy-system` only after confirming the model explicitly supports
  `system`, `max_tokens`, streaming usage options and `store:false`.
  No automatic compatibility retry, model discovery, vision assumption, or
  live verification is performed.
- Select OpenAI in **Models**, or set `MY_AGENT_PROVIDER=OpenAI` for a future
  approved restart. Existing controlled vision remains separately scoped by
  the provider/model capability profile and fresh artifact-specific approval.

## Anthropic

- Official paths: [console](https://platform.claude.com/), [API overview](https://platform.claude.com/docs/en/claude_api_primer),
  [Messages reference](https://platform.claude.com/docs/en/api/messages),
  [streaming](https://platform.claude.com/docs/en/build-with-claude/streaming)
  and [pricing](https://platform.claude.com/docs/en/about-claude/pricing).
- Configure `ANTHROPIC_API_KEY`, a documented exact
  `SORA_ANTHROPIC_MODEL`, `SORA_ANTHROPIC_PAID_CONFIRMED=yes`,
  `SORA_ANTHROPIC_REQUESTS_PER_DAY`, and
  `SORA_ANTHROPIC_REQUESTS_PER_MONTH`.
- Choose an Anthropic Messages text-streaming model compatible with the
  native `/v1/messages` route. SORA keeps top-level system instructions
  separate from user/assistant messages. No provider-native tools, extended
  thinking requests, vision, PDFs as raw payload, or other content-block modes
  are enabled. Approved locally extracted text can enter the existing chat
  and grounding flow; binary documents are not silently uploaded.
- Select Anthropic in **Models**, or set `MY_AGENT_PROVIDER=Anthropic` for a
  separately approved restart.

## Budget and first live acceptance

Use a day cap no higher than the month cap (maximum 10,000 each). Caps reset
at UTC day and month boundaries. Each reservation counts before transport
creation, regardless of the outcome. Connection errors, cancellations and
unknown usage can still count; a subsequent intentional request needs new
consent. Budgets are stored separately from chats; deleting chats does not
restock limits. Restoring an older database can restore older local counts;
keep providers disabled after recovery until usage is reconciled in the
provider console. Byte and output-token limits are local workload controls,
not input tokenizer guarantees or hard dollar caps. Model prices and cache
tiers vary; see the vendor console for billed usage and enforced spend.

A restart does not connect to any provider. The Models screen shows
configured-but-untested until a request actually succeeds. Set minimal
test limits and use only synthetic data. First obtain Saad's separate approval
for the exact provider, model, one request, and acceptable upper spend in the
provider console. Open a new empty chat without shared personal context;
use “Reply with OK.” Approve the named provider/model for this one request.
Verify output, adapter outcome, local accounting and console charges. A
timeout or disconnect is not proof that no request was billed. Do not retry
automatically or test the other provider without permission.

After further approval, exercise one short English question, one Bengali
question, one small coding diagnosis with an independent answer key, one
answer grounded in a synthetic approved document, and one multi-turn correction.
Check final text, state, citations, wire identity, usage and privacy separately.
Record real output quality separately from offline scripted results.

If missing config, inspect variable names and model compatibility without
printing the key. Authentication failure: check project permissions/key
rotation. HTTP 429 is a rate or quota signal, not proof of billing exhaustion.
A 5xx/529 indicates the selected service was unavailable; do not switch providers
automatically. Missing billing metadata is unknown. To deactivate, select
**Offline**; remove the paid confirmation and secret from the server process
before a separately approved restart, and revoke or rotate the old key in
the provider console. This does not delete local conversations.
