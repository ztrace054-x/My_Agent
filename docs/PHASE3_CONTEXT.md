# Phase 3 engineering report

## Live validation

At inspection, SORA had a listener on port 8001. The designated owner SQLite database contained six completed Gemini / gemini-2.5-flash assistant messages and three failed GroqCloud messages. It had no model_usage table. There are zero instrumented live turns available for a before/after comparison. Historical message counts cannot establish dispatch counts, stream timing, retries or failure causes. No private conversation text was read for this analysis. No Gemini request was generated. The Phase 2 HTTP fixture remains a separate synthetic sample.

## Context and tool policy

The existing store returns completed message history within its existing limits (31 rows and 48,000 characters). By default the engine passes that window through unchanged. SORA_CONTEXT_CHARS is an optional history-only soft budget from 1 through 48,000 Unicode characters. It excludes the trusted prompt and selected skill reference, which are assembled afterward. It is not a token limit.

When the optional budget is exceeded, preserve every user message in the input window, the latest five messages, and assistant text matching explicit decision language. Rank remaining assistant messages by lexical overlap with the current question and their associated user message, breaking ties by recency. Return selected messages in chronological order. If protected material exceeds budget, send the original window. SQLite history is unaffected. In the synthetic relevance case the selection used 94 of 242 history characters and retained all owner messages, the earlier agreement, relevant detail and recent turns. This measures selection only. Quality on natural conversations is unverified. Older decisions beyond the store window cannot be recovered by the selector, and implicit decisions in assistant text may be missed. No persistent memory or cross-chat retrieval was added.

Task planning is local and advisory. Categories distinguish ordinary chat, complex reasoning, coding/debugging, external research, security analysis and explicit tool requests. Each recommends a source (conversation, local project, supplied evidence, or an external source when needed). Classification uses English phrase matching and defaults to conversation when uncertain. It grants no permission and launches no tool. The conversation path currently has no registered external executors. Only the category is persisted with the dispatch; old rows remain unclassified.

## Requests, retries and timeouts

Existing per-chat request UUIDs deduplicate exact replays and reject conflicting payloads. SSE replays persisted text; there is no second inference on reconnect. The adapter has zero automatic retries. A new 30-second per-provider-instance cooldown following HTTP 401/403 rejects immediate subsequent submissions locally. Expiry allows another explicit submission. Concurrent requests already in flight are outside the cooldown. Existing socket and turn deadlines, cancellation and shutdown paths remain in force; accepted turns that fail can be retried explicitly with a new request ID. The fixture demonstrated one successful HTTP dispatch, no extra dispatch for a same-key replay, one rejected HTTP dispatch, and no extra dispatch for a fresh submission during cooldown.

## Measurement and evaluation

Run python scripts/context_performance.py DATABASE against a retained SQLite database. The report opens it read-only, partitions by provider and model, and reports completed streams, authentication failures, other failures via the overall failure rate, unfinished attempts, retries, attempts per dispatched turn, and external calls by task category. It groups input/output tokens and provider/application duration by assembled context size. Missing usage stays unavailable. The denominator for attempts per dispatched turn excludes submissions that never reached the provider. Authentication failures use the persisted message error; categorization assumes the current zero-retry implementation. Fixture identity comes from the selected database and provider profile; use the owner database for live measurements.

Per-metric medians require ten observed values within a bucket. Nearest-rank p95 requires twenty. Live input/output ratios, context/latency trends, tool usage rates, and monetary savings are currently unknown. No default history reduction or production rollout took place.

## Verification and recovery

Full backend suite: 311 passed, 1 opt-in live check skipped, 9 subtests passed. The HTTP contract test also passed separately after extending its assertions to cover cooldown and category reporting. Both frontend tests and desktop/mobile browser checks passed. The browser suite included creation, streamed replies, cancellation, history switching and deletion on an isolated fixture database. No UI, model, provider selection, or canonical system prompt changes.

Files: app/conversation/context.py, engine.py, providers.py, store.py, usage.py; scripts/context_performance.py; tests/test_context_selection.py and tests/test_conversation_engine.py; and this report. Starting checkpoint: feature/sora-core-skills at 3ebbb5c. Recovery bundle: work/sora-before-phase3.bundle in the workspace (verified with git bundle verify).

Phase 4 recommendation: after a separately authorized rollout, collect ordinary instrumented conversations with selection disabled. Obtain at least ten successful live turns, check coverage and compare context-size groups. Evaluate candidate budgets against an owner-reviewed continuity corpus before enabling any reduction. No Phase 4 work was started.
