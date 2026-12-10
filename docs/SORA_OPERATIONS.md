# SORA operations

## Start and stop

Use the repository’s hash-locked Python 3.12 environment and a dedicated OS account. Set `MY_AGENT_DB` to the private SQLite path and initialize the owner once with `python -m app.conversation.auth init`. For model-assisted work, configure Gemini in the service environment with `MY_AGENT_PROVIDER=Gemini` and supply `GEMINI_API_KEY` through the service’s secret configuration. A valid Gemini profile with no key can start the managed service without inference; malformed profiles still fail managed preflight.

Start with `python -m app.conversation.server`. The default listener is `127.0.0.1:8001`. Set `SORA_PORT` to select another loopback port. For the trusted HTTPS proxy, set `SORA_HTTPS_ORIGIN` to its canonical origin and use the private Unix socket described in [owner authentication](SORA_OWNER_AUTH.md). Preserve the expected Host and Origin.

Send SIGTERM, or use Ctrl+C for an interactive process. The server stops admission, interrupts active inference, persists terminal states and preserves committed partial replies. It closes the listener and drains or disconnects remaining HTTP handlers. Repeated signals during the drain follow the same stop path. The process retains its state locks through database writer exit. The application targets a five-second shutdown budget. If a worker or handler misses that deadline, the process exits with status 1 while holding its locks and the kernel releases them at process exit. An unresolved terminal write also yields status 1. Use a supervisor stop timeout longer than the application budget.

## HTTP health contract

Both health endpoints accept GET with the configured Host and require no session. They perform no upstream inference and disclose no provider credentials, conversation data, session information, or state paths.

| Endpoint | Status | JSON |
|---|---|---|
| `/api/v1/health` | 200 | `{"status":"ok","version":1}` |
| `/api/v1/ready` | 200 | `{"status":"ready"}` |
| `/api/v1/ready` | 503 | `{"status":"unavailable","reason":"<code>"}` |

Readiness reasons are `owner_unavailable` for missing owner initialization, `storage_unavailable` for an unavailable state store or writer reservation, `storage_recovery` for an unresolved terminal update, and `draining` after shutdown begins. Checks exercise key tables and writer reservations without modifying state. They do not establish full database integrity, check an upstream key or quota, or predict free inference slots. Use authenticated provider status and structured logs for observed outcomes.

The reserved health or cancellation handler groups can return 429 with `{"error":"http_capacity"}` at their own limits. At the hard connection cap excess connections may close before an HTTP response. Probe on a trusted ingress with appropriate connection limits.

## Work without a model provider

Readiness, proxy startup, and post-backup readiness checks cover local owner
authentication and SQLite. Monitoring still reports a provider warning when
provider status is `NOT CONFIGURED` or `ERROR`. The authenticated Provider panel
shows the model status independently; readiness does not test connectivity.

- Use owner-local Memory and Knowledge Base search to read saved material.
  Workspace guidance and owner-stepped tasks can retrieve scoped references
  from shared knowledge and the local advisory cache. Cache entries are not a
  live advisory refresh.
- Import or inspect approved artifacts, review recorded evidence, check task
  progress, and draft/finalize reports or retain lessons using the existing
  workspace and exact-snapshot approvals. These are deterministic local
  operations, not model-generated findings.
- An approved `/skill OPERATION_ID review QUESTION` with no usable provider
  configuration returns only the validated local inspection and says the
  model-assisted review was not run. It does not load additional review
  context or send anything. If a configured provider fails at runtime, use
  the exact `/skill OPERATION_ID` command for the local result instead.
- Ordinary model chat, synthesized `/kb QUESTION`, and Deep Research do not
  become offline answers. Use Knowledge Base search for excerpts, not a
  synthesized answer. SORA does not silently switch providers or retry.

## Timeouts and limits

- `MY_AGENT_TIMEOUT` is the overall inference deadline in seconds, with a default of 30 and an allowed range of 1–180. The deadline includes context preparation, provider work, and output processing.
- Provider stages have caps of 5 seconds for DNS, connection and TLS together, 15 seconds for request write and response headers, and 10 seconds for the first upstream SSE line or any subsequent line. Each cap is clipped by the remaining overall deadline. A phase timer also catches a peer that dribbles bytes within a single line.
- Cancellation and deadlines shut down the tracked transport, including close-delimited streams. System DNS cannot be interrupted inside libc. SORA bounds outstanding DNS lookups to four and releases the inference worker when its lookup deadline expires. A provider POST may have reached the remote service before local interruption. SORA does not automatically replay it.
- The server admits 48 simultaneous connections, including 24 ordinary request handlers, 12 SSE subscribers, and separate groups of four for health and four for cancellation. Ordinary connections have a ten-second limit. SSE subscriptions have a 195-second limit and send a comment heartbeat after one quiet second. A reconnect replays the persisted prefix.
- Inference allows eight active turns per process and one per conversation. JSON bodies are limited to 32 KiB, input messages to 4,000 characters, and assistant output to 64,000 characters. Provider SSE is capped at 65,536 bytes per line and 4,000,000 bytes in total. The conversation list and message history return up to 100 rows per page. Use `conversations?offset=N` and `conversations/<id>?before=SEQ` to read older pages. The browser provides controls for both.

## Logs and troubleshooting

The managed entry point writes JSON lines to stderr. Events include UTC `timestamp`, `level`, `event`, and `component`. Where applicable, they also include `request_id`, `turn_id`, `reason`, `stage`, `status`, or `duration_ms`. Application responses supply a service-generated `X-Request-ID`. Logs use predefined failure reasons and omit request bodies, prompt and response content, cookies, passwords, authorization headers, upstream payloads, and provider keys. Configure the proxy to preserve those privacy boundaries.

For a 503, check readiness and correlate the response ID with logs. `terminal_write_failed` means a terminal result could not be written. SORA rejects new inference while that work is pending and periodically attempts one SQLite terminal update, without submitting inference again. A still-blocked write moves behind other queued writes. `terminal_write_recovered` records a successful write or verification of the expected terminal state. `terminal_write_superseded` means the message was removed or already has a different durable terminal outcome; SORA does not recreate or overwrite it. The same request UUID and text resolve to the existing turn. If storage remains unavailable, check free space, database permissions, and competing writers. Investigate corruption using the verified recovery procedure, and keep the original data available.

A timed-out or cancelled ordinary turn can retain committed partial text.
For known provider failures the saved ordinary chat turn includes a short
diagnostic when space permits. Wire error codes and stop behavior are unchanged.
Evidence-report text is only published with a successful terminal commit after
redaction. Stalled browser streams can reconnect or reopen the saved chat.

| Signal | What it establishes |
|---|---|
| `provider_timeout` | A request deadline passed, not why. Check the optional transport stage in the private logs. A later manual success does not identify the original cause; the remote service might have seen the first request. |
| `provider_quota` | Upstream [HTTP 429](https://www.rfc-editor.org/rfc/rfc6585#section-4) or cooldown after it; this adapter does not distinguish a transient rate limit from quota exhaustion. Check provider usage, quota and rate limits before resubmitting. |
| `groq_quota_stop` / `provider_quota_budget` | Local stop marker after a limit signal, or an estimate that blocked sending. Neither proves exhausted billing credit. Review usage before clearing the marker. |
| `provider_http_error` / `provider_error` | An upstream HTTP failure or an otherwise unclassified failure, not evidence of a quota problem. Check configuration, provider status and redacted diagnostics. |

Do not log credentials or upstream response payloads. SORA does not
automatically resubmit or switch providers.

## Safe restart, backup and recovery

1. Stop the trusted proxy and prevent automatic service restart for backup or cutover. Send SIGTERM and wait for process exit. Stop the local tools and external jobs that can write either database.
2. Run the Phase 11 [backup, verification, and restore procedures](SORA_BACKUP_RESTORE.md). Backup refuses while the service owns its database lock or an independent SQLite writer is active.
3. Restart with the same private state path, or point the service to a verified fresh restore destination. Startup marks unfinished turns interrupted and preserves committed text. Restore revokes the copied sessions before publication.
4. Verify liveness, readiness, fresh sign-in, and representative completed and interrupted turns before reopening the proxy. A stale owner-owned Unix socket can be reclaimed only after the shared proxy lock is available and a connect is refused. Investigate a live listener or unexpected file before taking further action.

## Offline fault-injection results

Run `python3.12 -m scripts.evaluate_failure_recovery --samples 20` from
the repository root. The suite uses disposable SQLite databases and a
scripted provider. It covers failed commits, ambiguous commit acknowledgments,
removed or superseded terminal rows, a blocked recovery queue head, restart
and same-ID replay, cancellation, a timeout signal, partial stream failure,
output budget exhaustion, insufficient grounded evidence, and an unapproved
tool request. It does not make network or external action calls.

| Metric | PR #48 merge baseline | Revised recovery |
| --- | ---: | ---: |
| Full scenario checks passed | 180/240 | 240/240 |
| Durable state consistency | 240/240 | 240/240 |
| Duplicate-prevention invariants | 240/240 | 240/240 |
| Tail completed within two ticks while head fault persisted | 0/20 | 20/20 |
| Instrumented terminal write attempts | 280 | 260 |
| Scripted model dispatches | 180 | 180 |
| Blocked-head scenario duration, median / p95 | 2.402 / 2.663 ms | 2.508 / 3.057 ms |

Baseline revision: `158b720`. Use the same script in detached baseline and
candidate worktrees. The measurements use 20 samples per scenario and two
warmups per scenario on Linux / Python 3.12.16 / SQLite 3.53.1. Latency
values are the median of sample-run percentiles from three interleaved
runs. Scenario time includes disposable fixture operations but not startup
or the wall-clock maintenance interval. The prior agent suite remained
at 340/340. The changes reduce wasted attempts and unblock later rows,
not the time of every individual database operation.

Recovery is limited to local terminal-state reconciliation. If storage is
unavailable or a row is still unresolved, admission remains degraded; a
restart may mark a streaming turn interrupted, but never resumes inference,
replays a tool, or claims that an external action completed. This benchmark
does not replace process-shutdown, real-storage, or backup/restore testing.
