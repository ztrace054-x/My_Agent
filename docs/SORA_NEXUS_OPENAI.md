# NEXUS I: explicit OpenAI endpoints and bounded local tools

The ordinary path stays on Chat Completions. OpenAI remains opt-in. An owner
can explicitly select the fixed OpenAI Responses endpoint with
`SORA_OPENAI_ENDPOINT=responses`, a supported exact model, developer-message
schema, and the existing paid configuration and request caps. The server
requires the selected endpoint in each Responses consent. A failed attempt
does not trigger a retry, endpoint substitution, or provider fallback.
No claim of live connectivity, retention entitlement, or account access
follows from this offline profile.

| Model | Chat Completions | Responses | Functions in this release |
| --- | --- | --- | --- |
| `gpt-6-luna` | Text | Text | Chat uses `reasoning_effort: "none"`; Responses uses its native schema |
| `gpt-6.1-terra` | Text | Text | Responses only |
| `gpt-5-nano`, `gpt-4.1-nano` and listed retired snapshots | Disabled | Disabled | No automatic replacement |
| Other owner-configured models | Existing explicit Chat text contract only; unverified | Disabled | No inferred capability |

OpenAI documents [Luna](https://developers.openai.com/api/docs/models/gpt-6-luna),
[Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra),
[retired model IDs](https://developers.openai.com/api/docs/deprecations),
[streaming events](https://developers.openai.com/api/reference/resources/responses/streaming-events),
and [function calling](https://developers.openai.com/api/docs/guides/function-calling).
Both active profiles document structured outputs; NEXUS does not expose
arbitrary structured-output schemas to chat. On modern Chat the app uses
developer messages, `max_completion_tokens`, and usage trailers. Responses uses
developer messages, `max_output_tokens`, terminal usage, and `store:false`.
That flag is not a promise of zero vendor-side retention. Responses latency
includes buffering until terminal validation; this opt-in subset excludes
multimodal input, provider-hosted tools, and unknown stream item types.

## Tool authority and cost

- `/calc` runs locally without provider dispatch.
- `/verify-calc` offers only the exact owner-provided expression as a strict
  calculator schema, while paid opt-in and the calculator flag are active.
  The owner session is checked again before local execution. Tool arguments are not acted on until the complete correlated stream is
  validated. The result is computed locally; there is no second request.
- `/verify-calc-roundtrip` is a distinct Responses-only protocol rehearsal.
  It remains off unless `SORA_OPENAI_CALCULATOR_ROUNDTRIP=yes` and the ordinary
  calculator and paid flags are on. It requires approval for up to two paid
  requests, including disclosure of the one local arithmetic value. It
  rechecks authorization and reserves budget before a second dispatch.
  The second input replays only the isolated original input, the correlated
  reasoning/function items, and the calculator result. It includes no
  conversation history, private documents, Memory, or Knowledge Base. It
  offers no further tools, and mismatched provider output is not rendered
  as confirmation of the local result.
- The authenticated workspace artifact review endpoint accepts optional
  `statistics_column` for an owner-approved supplied CSV. The scoped tool
  calculates an exact count, min, max, mean, and range and returns the original
  source digest. No raw rows, filesystem paths, or provider call are needed;
  malformed columns or rows are rejected, not filled or guessed.
- No model output grants authority. The registry is not an arbitrary shell,
  filesystem interface, outbound networking layer, or offensive workflow.
  Existing read/research/report interfaces keep their separate permissions.

Usage records can carry the fixed endpoint, serialized request JSON bytes,
and provider-reported totals and subset counts. Bytes are not billed tokens;
cached and reasoning counts are not added to total counts. Old records and
missing reports remain unknown. Portable logical exports do not carry the
new transport telemetry; a normal physical database backup does. Request
caps are not a dollar ceiling. The offline estimate requires a matching
dated rate card; current Luna/Terra estimates additionally require explicit
standard short pricing and known cache-write count. No missing usage is
treated as free or independently reconciled billing.

## Future activation

No live requests were authorized for this candidate. Keep the key out of
chat, Git, logs, and browser storage. After a separate owner decision, use
a disposable loopback instance, a dedicated restricted API key and a low
provider-side hard limit if available. First approve a synthetic text test,
then separately approve a one-attempt calculator probe. A two-attempt
roundtrip is optional and needs its own narrow approval. Compare receipts
with the provider console before any personal workflow.

## Private NEXUS II offline review

All optional behavior remains off by default. The internal Python API
`engine.local_tasks.run(plan, grant, session, cancelled=...)` accepts only
trusted application plans and live owner callbacks. Never deserialize grants
from a request. Bind the callback to the current authenticated owner, session,
project, resources and permissions. The runner has no paid
transport or write tool. A trusted workspace root must be supplied separately
for the existing isolated workspace worker. GitHub and documentation operations
interpret already approved snapshots and never fetch arbitrary URLs. Receipts
include digests, not raw results. Do not reuse a task ID for another plan.
On explicit resume with fresh authority, supply matching previous outputs
or let the runner reconstruct eligible immutable report inputs once per
step and check their original digests. The result lists these keys under
`rebuilt`. Mutable reads require a new authorized task. If contention
persists through cleanup, startup marks the unfinished claim interrupted.

### CORTEX private plan compiler

Trusted Python callers can build a plan without execution using
`engine.local_tasks.plan_request(project, task, request, sources=(), documents=())`.
Inspect the steps and obtain an independent live grant for that fingerprint.
The supported requests include `calculate 1+2 as json`, `summarize csv amount as markdown`,
`extract json name as json`, `compare documents as json`, `review assessments as markdown`
and `compare memory and knowledge limit as json`. Each accepts either output format.
Supply a tuple of (name, bytes) pairs for CSV, JSON or Markdown, or explicit
bound document IDs for a project comparison. No other files are opened.
Empty searches fail the step. Comparisons retain source keys and distinguish
different, matching and missing numeric assignments. Only explicit corrections
in project Memory can be marked as owner corrections. Review all conflicts.
No new chat command or HTTP permission is implied.

The existing model, endpoint, context, budget and session checks still apply.
`SORA_OPENAI_MEAN_TOOL=yes` permits the separate `/verify-mean 2,4,6`
request with boolean `approved_mean`. Only the integer list is offered.
The separate `/verify-mean-roundtrip` requires `SORA_OPENAI_MEAN_ROUNDTRIP=yes`
and `approved_tool_roundtrip` plus mean approval. Either Chat continuation additionally
requires `SORA_OPENAI_CHAT_ROUNDTRIP=yes` and the corresponding tool,
roundtrip and request-specific approvals. Do not enable these during review.

Optional `SORA_OPENAI_TURN_NANO_USD` is a positive integer number of
billionths of a dollar for a single turn. Under standard text pricing, reserve
the entire 1,050,000-token input window at the long uncached rate plus the
requested completion allowance on every attempt. Unknown bounds deny the
request. The receipt estimate uses reported standard short usage only,
including cached tokens as a subset and reasoning inside output. Missing
counts remain unknown. This is neither an invoice nor a provider-side cap.
Price reference checked 2026-12-18 at https://developers.openai.com/api/docs/pricing.

### Authenticated local snapshot tasks

Local HTTP only, under the normal authenticated API prefix and CSRF checks.
POST `local-tasks/preview` with an object containing only `plan`. Its
fields are `task` (fresh opaque ID), `project` (label only), and `steps`.
Each step has exactly `key`, `tool`, `resource` (display label), `parameter`,
`content` (base64 bytes or empty string), and `needs` (earlier keys only).
For example, to compute statistics over a supplied numeric column use

```json
{"plan":{"task":"example-1","project":"demo","steps":[
  {"key":"stats","tool":"csv_statistics","resource":"values.csv","parameter":"x","content":"eAoyCjQKNgo=","needs":[]},
  {"key":"summary","tool":"report","resource":"local","parameter":"json","content":"","needs":["stats"]}
]}}
```

Review the exact plan, input digests and destination. POST the same plan
plus `approval_id` from preview and `approve: true` to `local-tasks/execute`.
For an already approved identical plan use the string `reuse` instead of
true. False never approves. Completed replays return digest receipts only.
Send only the ID as `approval_id` to `local-tasks/revoke`. A new login,
restart or 120-second expiry invalidates the preview. At most 64 previews
are retained, in memory, with no supplied bytes. No file path, URL, model,
persistent Memory or KB access is available here. Treat outputs as untrusted.
Permitted operations are calculate (expression), csv_statistics (column),
json (top-level field), sha256, markdown, assessment (supplied evidence
CSV), kev (supplied record) and report (json or markdown). All operations
are local, with at most eight steps, 480 KiB per snapshot, 1 MiB combined
before the HTTP body cap, and 64 KiB per encoded step result. Private results
are not stored. Reapprove interrupted work before resuming.

A completed result replay can be receipt-only. Check `result_available` on
replays before claiming the deliverable was returned. It is false if any
terminal result is missing, even when verified intermediate outputs are
present. This does not change the durable completion state, grant authority,
or rerun a completed task.

### APEX I local requests

The authenticated loopback preview also accepts this alternative plan shape.

```json
{"plan":{"task":"example-2","project":"demo","request":"Please average the CSV column x as JSON.","sources":[
  {"name":"values.csv","content":"eAoyCjQKNgo="}
]}}
```

This example returns a mean of 4. Supply base64 snapshots, preserve field case
and choose JSON or Markdown. Read the preview parameters, dependencies and
digests before approving. Use the same execute and revoke operations as above.
Refreshing an identical preview in the same session keeps the same approval
ID and expiry. It grants no new permission. Keep the first verified
`outputs.summary.result` locally if needed. Check both `state` and
`result_available`. A receipt without the result cannot deliver an artifact.

| Example request | Supply |
| --- | --- |
| Find the mean of Total in the CSV as JSON | One or more CSV files, separate statistics per file |
| Extract the field owner from JSON as Markdown | JSON objects with a top-level owner field |
| Read the PDF as JSON | PDF text pages, no OCR |
| Compare the documents as JSON | Two to seven plain text, Markdown or PDF files |
| Review GitHub org/repo at COMMIT file main.py as JSON | Replace COMMIT with the full revision. Supply repository metadata then the matching file API response as JSON |
| Compare official documentation as Markdown | Snapshots named by distinct exact URLs in the local OFFICIAL list |
| Prepare a remediation report as JSON | One evidence CSV and one KEV record containing a required action |

These are bounded request patterns. The planner rejects unrecognized instructions.
Bengali forms and additional examples are exercised in `tests/test_apex.py`.
Document comparisons cover lines and simple numeric assignments. GitHub and
documentation citations identify supplied snapshots. The service does not
fetch or authenticate their origin. Report guidance matches explicit CVE IDs.
Applicability remains unknown and findings remain unverified. Treat all source
material as untrusted data. No automatic write, chat dispatch or paid fallback occurs.

Trusted application callers can use `plan_source(project, task, request, path=..., sha256=...)`
with an independently configured workspace and a fresh grant for the plan.
Use `plan_request` and bound document IDs for project comparisons. Those
readers remain inaccessible to the snapshot endpoint.

### Checking a paid profile offline

Run `python -m app.conversation.openai_preflight` in an isolated server
environment. It checks the OpenAI option independently of active provider
selection. It neither sends a request nor changes the service. Exit code 1
means the profile needs attention. Only locally recognized model and endpoint
names are reported. Review request caps, the model profile output allowance,
the dated price snapshot, conservative reservations and tool switches.
A successful check cannot establish remaining quota, actual charges,
endpoint entitlement or live answer quality. The local compatibility table
and prices need reconfirmation before separately authorized live acceptance.

Both native endpoints bind any confirmation to the verified local receipt,
call and original output. Any mismatch invalidates the continuation. Repeated
calls, tool chaining and automatic paid retries remain disabled.

On a busy SQLite request-ID lookup, the conversation engine opens one
additional read transaction for the same conversation, request and text.
Only an existing message ID can be recovered. A missing row still fails,
a content mismatch remains a conflict and a persistent lock returns 503.
No paid call, reservation, history poll, writer or failed commit is retried.
