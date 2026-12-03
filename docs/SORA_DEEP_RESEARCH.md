# Deep research

Start a normal authenticated SORA chat turn with `/research <question>`. For
example: `/research How do the approved calibration and maintenance procedures differ?`
Nothing changes for ordinary questions or `/kb`.

SORA plans distinct search queries, retrieves and deduplicates excerpts, then
assembles findings by subquestion. Like `/kb`, the answer is extractive: it uses
source quotes SORA can check verbatim and shows the corresponding document and
chunk. Unsupported sections are marked as such. SORA verifies excerpt
provenance, not that a source is correct, current, or sufficient by itself.

Only knowledge-base documents the owner marked as shared are eligible. The
research model calls do not receive previous chat turns, owner memory, or skill
references. There is no web-search connector or skill execution in this mode.
The provider still receives the question and selected excerpts; share only
documents you are comfortable sending to your configured provider.

The existing chat stream displays progress as short entries in the saved reply.
The usual Stop action can cancel any phase. The turn journal records phase names;
operational events and model usage use the existing turn IDs and diagnostics.
Progress and events do not include query strings or source text. An incomplete,
cancelled, or quota-limited run does not publish an unverified answer.

| Environment variable | Default | Accepted range |
| --- | ---: | ---: |
| `SORA_RESEARCH_MAX_STEPS` | 3 retrieval steps | 1–5 |
| `SORA_RESEARCH_MAX_OUTPUT_TOKENS` | 1536 requested output tokens across model calls | 768–4096 |
| `SORA_RESEARCH_MAX_INPUT_BYTES` | 24,000 serialized prompt bytes across model calls | 8,192–65,536 |
| `SORA_RESEARCH_TIMEOUT` | 45 seconds, capped by the normal provider timeout (usually 30 seconds) | 1–180 |

At most two provider calls are made (no automatic retries). Planning uses at
most 256 requested output tokens, taken out of the same budget; it is skipped
for a one-step run or when the prompt budget is too tight. Synthesis is skipped
when there is no eligible evidence. Input is bounded by bytes because the
backend has no provider-independent tokenizer. The per-call prompt limit and
existing knowledge limit still apply. The default provider remains Gemini.
