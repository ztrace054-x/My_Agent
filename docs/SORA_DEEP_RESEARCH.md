# Deep research

Start a normal authenticated SORA chat turn with `/research <question>`. For
example: `/research How do the approved calibration and maintenance procedures differ?`
Nothing changes for ordinary questions or `/kb`.

The reviewed Deep Research prompt profile guides both stages. Its synthetic examples illustrate uncertainty and conflicting evidence. The existing JSON contracts and budgets still apply.

SORA plans distinct search queries, retrieves and deduplicates excerpts, then
assembles findings by subquestion. Like `/kb`, the answer is extractive: it uses
source quotes SORA can check verbatim and shows the corresponding Knowledge
Base document and chunk or the Wikipedia article URL. Unsupported sections are marked as such. SORA verifies excerpt
provenance, not that a source is correct, current, or sufficient by itself.

Knowledge Base retrieval uses documents the owner marked as shared. To also
search the public English Wikipedia corpus, set `SORA_RESEARCH_WEB=1` in the
server process environment and restart SORA. This enables Wikipedia search for
both `/research` and the Deep research composer toggle. The free MediaWiki
Action API supplies plain-text article introductions. Coverage is limited to
English Wikipedia articles.

When enabled, SORA sends up to 240 characters of each research subquery to
Wikipedia. Keep sensitive questions in local-only research by leaving this
setting disabled. SORA excludes chat history, owner memory, skill references,
and Knowledge Base excerpts from Wikipedia requests. The configured model
provider receives the question and selected evidence. Both local and web
excerpts are treated as untrusted text.

Each step makes at most one HTTPS GET to the fixed Wikipedia API endpoint,
requesting up to two 1,200-character extracts. SORA caps each response at 32 KiB,
checks all resolved addresses before connecting directly to a validated
endpoint, validates TLS for the configured hostname, and rejects redirects.
Search results supply no request destinations. Unavailable web evidence leaves
the shared Knowledge Base available within the existing turn deadline. Web
excerpts use the same prompt budget and exact-quote validation as local sources.

The existing chat stream displays progress as short entries in the saved reply.
The usual Stop action can cancel any phase. The turn journal records phase names;
operational events and model usage use the existing turn IDs and diagnostics.
Progress and events do not include query strings or source text. An incomplete,
cancelled, or quota-limited run does not publish an unverified answer.

| Environment variable | Default | Accepted range |
| --- | ---: | ---: |
| `SORA_RESEARCH_WEB` | 0 (disabled) | 0–1 |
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

## Offline resource profile

Research now measures its empty synthesis prompt once per turn, then budgets
each excerpt by its exact contribution to the nested UTF-8 JSON. It still
assembles and checks the final prompt before dispatch. This reuses only a
request-local byte count; no excerpt, retrieval result, model output, or
authorization decision is cached between turns.

Run `python -m scripts.research_resource_eval --samples 30` from the repository
root. To compare against the merged #63 baseline, use a separate worktree at
`a8179d0`, then run the same script from that worktree's root with
`PYTHONPATH=.` and the absolute path to this branch's
`scripts/research_resource_eval.py`. Use a fresh disposable database per run
as the script does. It uses synthetic English/Bengali material, a fixture
provider, and the real Engine and SQLite stores. No provider or research web
requests are sent.

| Workload | Median wall, before → after | Median CPU, before → after | Research prompt builds | Prompt bytes | SQLite statements | Fixture calls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Chat + Memory (control) | 5.81 → 5.66 ms | 4.97 → 5.17 ms | 0 | 3,313 | 41 | 1 |
| Grounded /kb (control) | 9.55 → 9.40 ms | 8.65 → 8.69 ms | 0 | 4,234 | 127 | 1 |
| Sparse research | 11.34 → 10.56 ms | 10.45 → 9.90 ms | 4 → 3 | 8,686 | 142 | 2 |
| Dense research | 38.01 → 28.33 ms | 37.12 → 27.78 ms | 32 → 3 | 23,715 | 642 | 2 |

Times are from 60 samples per variant, alternating the baseline and changed
research implementation in the same process; controls use identical paths.
Dense wall p95 fell from 59.21 to 42.65 ms. Separate worktree runs confirmed
the dense build-count and allocation improvements; sparse timing varied
between runs. Median traced peak Python allocation averaged about 187 → 177
KiB for dense research and stayed about 65 KiB for sparse research. Allocation
measurements are separate from timing and exclude SQLite native allocations
and process RSS. SQLite counts are trace callbacks, including transaction and
FTS work, not disk I/O. Static counts are unchanged unless shown with arrows.

Both variants selected the same ordered excerpts in the fixture (29 dense and
2 sparse); prompt bytes and fixture calls were unchanged. A byte-boundary
regression test covers quotes, backslashes, newlines, Bengali and emoji against
the complete wire prompt. This is a local processing improvement, not a
claim about production latency, provider tokens, or live answer quality.
Database and provider behavior remain unchanged; no cross-turn caching or
retrieval changes were needed.
