# Phase 2 usage observability

## What is counted

The conversation POST starts a monotonic timer before validation. A new accepted turn reserves a user/assistant pair in SQLite and starts a worker. The worker selects history, and the adapter prepends the canonical system prompt and any matching local references. The instrumentation counts the adapter's outbound HTTP dispatch attempts, including failed ones. Duplicate submission keys, reading history, replaying browser events, loading a text reference, and running a synthetic provider without HTTP do not increment this count. Historical message and event records have no outbound-request identifiers or provider timings, so historical aggregates cannot be reconstructed reliably.

Each dispatch generates a UUID and writes an initial row immediately before the HTTP call. A process failure in the tiny interval between insertion and dispatch can leave an unfinished attempt; these records do not prove that the upstream server received the request. Completion updates the same row. A telemetry write failure emits a fixed warning and permits the conversation to continue. An abrupt exit or unavailable SQLite storage can therefore leave incomplete measurements. Completed rows contain UTC timestamps, counts and elapsed times. Provider/model identity comes from the associated assistant message. Deleting that message also deletes its usage records.

The current conversation engine registers no executable external tools. Its external invocation count is structurally zero. Skill references are local text. A future executable tool needs a counter at its execution boundary. The transport currently has no automatic retry; an additional dispatch on the same worker control gets the next attempt index. The count of indices greater than zero reports retries, independently of failures.

## Timings and context

Provider duration covers adapter transport and stream parsing, excluding time suspended while the worker persists returned deltas. First-content latency runs from dispatch until the first nonempty content delta. Total application latency runs from entry into the POST handler through processing and terminal message persistence. This is the lifecycle of the asynchronous turn; browser rendering and client-to-server transit are outside that interval. Non-provider time is total application time less provider duration. Timings use the monotonic clock. Provider success means a complete upstream stream with a stop reason and completion marker. The messages table separately records application outcome.

Context size is the number of messages and Unicode characters in the assembled provider messages, including the system message and any selected skill. To inspect growth, compare these counters for consecutive attempts in the same chat by joining model_usage.message to messages.id and ordering by message sequence. Neither character count nor payload length is a token estimate.

## Tokens and privacy

Gemini requests ask for streaming usage with stream_options.include_usage. The adapter examines streamed usage objects including a final metadata-only chunk with empty choices. It accepts only nonnegative integer prompt, completion, total, and completion_tokens_details.reasoning_tokens fields. Reasoning is a reported detail, never added again to the total. Unreported fields and unmapped tool-use tokens remain NULL. Native Gemini field names are not interpreted on this endpoint. Only operations metadata is written to model_usage; no raw payload, provider header, document, credential, prompt, or response text is stored there.

## Reproduce and inspect

From the repository root, use the existing Python environment:

    SORA_PRINT_FIXTURE_BASELINE=1 python -m pytest -q -s tests/test_conversation_engine.py -k openai_wire_contract
    python scripts/usage_baseline.py /path/to/conversations.sqlite3

The first command creates a temporary SQLite database and an HTTP fixture. The success response includes known usage values, and the second request deliberately returns HTTP 401. The replay of the successful user submission has the same idempotency key. The second command reads an existing database without initializing or modifying it. NULL averages mean there are no observed values. Token averages exclude requests lacking that field. Results cover retained observations only. No production migration runs until an instrumented application opens the database.

## Recorded offline baseline

A standalone execution on November 28, 2026 produced the following observations. The upstream was a loopback HTTP fixture. Its declared token counts test extraction; they do not measure Gemini billing or real model tokenization.

| Metric | Observed value |
|---|---:|
| Model HTTP attempts | 2 |
| Successful / failed / unfinished | 1 / 1 / 0 |
| External tool invocations / retries | 0 / 0 |
| Mean reported input / output / total tokens | 23 / 4 / 27 (1 reporting request) |
| Mean reported thinking / tool-use tokens | 1 / unavailable |
| Mean provider duration, both attempts | 0.93 ms |
| First content, successful stream only | 0.95 ms |
| Mean total application / non-provider duration | 5.73 / 4.80 ms |
| Mean assembled context | 3 messages, 2,728 characters |

First content and overall provider duration have different sample populations. The second turn included more context than the first. The run used zero live Gemini requests. Actual Gemini timing and usage-field coverage remain unmeasured. For Phase 3, begin with retained real-turn measurements, report sample counts and percentiles per outcome and context size, and evaluate optimization only where those measurements indicate a material cost.

## Verification

The full backend run passed 302 tests and 9 subtests, with one opt-in live test skipped. A subsequently added restart/retry persistence test passed separately. Both frontend tests and the existing isolated desktop/mobile browser checks passed. The UI, prompt and provider/model selection have no changes. No push or deployment was performed.
