# Gemini provider

A configured Gemini provider starts as `DISCONNECTED` after restart.
The header has no connection result yet. A model attempt can change the
state to `CONNECTED` or `ERROR`. Missing configuration has a separate
`NOT CONFIGURED` state. Local Memory save and recall need no model attempt.


The running Groq release always constructed GroqFree, ignoring GEMINI_API_KEY.
Select explicitly with MY_AGENT_PROVIDER=Gemini. Set GEMINI_API_KEY privately in
that server process. MY_AGENT_MODEL defaults to gemini-2.5-flash and may select
another Gemini text model available to your account. Restart the server after
changing its environment. Credentials are not accepted by the browser or stored
in SQLite. Google endpoint: https://generativelanguage.googleapis.com/v1beta/openai.
Reference: https://ai.google.dev/gemini-api/docs/openai

Start from the project root: python3 -m app.conversation.server
Dashboard: http://127.0.0.1:8001
For an authorized synthetic inference check: python3 scripts/check_live_conversation.py --live

Gemini is the default when `MY_AGENT_PROVIDER` is unset. To use Groq, set `MY_AGENT_PROVIDER=GroqCloud`.
Existing GROQ_API_KEY, free-plan confirmation and quota-stop
safeguards remain intact. There is no automatic provider fallback or retry.
Both providers require approval to send each message and bounded recent history.
SQLite path and schema are unchanged; provider errors remain sanitized.
Changing providers can send existing history to the selected provider after
approval. Use a fresh conversation for verification.

For subsequent Gemini starts, use scripts/start_gemini.sh with GEMINI_API_KEY
already exported in that terminal. The launcher does not save the key to disk.

## Diagnosing an incomplete stream

SORA posts streaming Chat Completions to
`/v1beta/openai/chat/completions` with the selected model, bounded messages,
usage requested and an output cap when configured. The
[compatibility interface](https://ai.google.dev/gemini-api/docs/openai)
uses choice deltas. The [native GenerateContent API](https://ai.google.dev/api/generate-content)
uses a different response format. Check the active provider and model in
Models since the process settings and owner selection can override defaults.

Connect, headers, first byte and idle deadlines are 5, 15, 10 and 10 seconds
within the overall turn deadline (default 30 seconds). The adapter reads
bounded [SSE events](https://html.spec.whatwg.org/multipage/server-sent-events.html)
through the blank line and joins data fields. Text, a choice-zero `stop`
and a complete `[DONE]` event are required for success. A final empty delta
can carry `stop`. A [usage chunk with empty choices](https://platform.openai.com/docs/api-reference/chat/create)
can follow it. Neither usage nor a heartbeat establishes completion.

EOF or a read disconnect before completion interrupts the reply. A length
finish preserves its last text delta and remains incomplete. Malformed
data, empty responses, timeouts, authorization errors and quota failures
fail the turn. See [Google troubleshooting](https://ai.google.dev/gemini-api/docs/troubleshooting).
Ordinary chat persists partial text. Grounded and report paths still withhold
unvalidated output. Browser reconnection replays SQLite, with no inference
retry. Check storage recovery separately if terminal writes are pending.

The #101 offline fixture reproduced “Ready,” followed by `incomplete_stream`
and `ERROR` on early EOF. The status reflects the last provider outcome and
cannot establish the original cause. Cancellation and local storage errors
do not by themselves mark the provider unhealthy. A successful explicit
next request can restore `CONNECTED`.

For an owner-approved diagnostic, first check the selected model and existing
sanitized turn reason and timeout stage. Only with separate quota approval,
use one synthetic request in a fresh chat and record HTTP status, elapsed
time, finish reason, whether usage and the final marker arrived, and any
storage error. Keep bodies, headers, credentials and private history out of
the record. Stop after that attempt.

### Restricted evaluation

The Gemini live evaluation stays blocked. The offline compatibility gate
rejects duplicate keys, blank message text and non-Boolean usage flags.
The [model deprecation notice](https://aistudio.google.com/docs/deprecations#gemini-2.5-flash-models)
documents redirection of the default alias starting December 1, 2026.
No serving revision or billable bound follows from a model string.
`scripts/gemini_accounting.py` is a sequential mock rehearsal with a
fictional native model. It has no registered route, network implementation,
credentials or CLI. Native counts cannot authorize compatibility calls.
