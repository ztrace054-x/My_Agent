# SORA backend milestone

The engineering checkout is the existing work/MY_AGENT repository on feature/sora-core-skills, based on the frozen UI at eb5b9e4. The checkout archive and consistent SQLite snapshots are under work/backend-backup in this workspace. The original Gemini service runs from /home/saad/Downloads/MY_AGENT_Groq_Free on 8001. Port 8002 runs the disposable Phase 1 demo. Neither service was replaced.

## Requests and identity

The conversation API records a turn in SQLite, the engine builds recent history, and the adapter sends a system message followed by optional reviewed reference material and conversation messages. The service streams stored response deltas to the browser. Credentials remain server-side. Gemini uses the existing Google OpenAI-compatible chat endpoint with bearer authentication and gemini-2.5-flash. To start the feature checkout for a future rollout, use the existing scripts/start_gemini.sh with GEMINI_API_KEY privately exported and the production port available. Do not run a second writer against the same database.

config/sora-core.md defines SORA's identity, Saad as owner, language matching, evidence discipline and instruction hierarchy. Persistent chat history is separate from the prompt. Model compliance is probabilistic.

### Chat message integrity

Send and Enter accept up to 4,000 Unicode code points including the mode
prefix. The composer keeps the entire draft for correction on overflow.
On the #101 baseline Chromium clipped a 4,001-character multiline insertion
at the textarea's native maximum before submission. The old submit check
also counted UTF-16 units, so some emoji used two places in the UI.

The JSON message route returns HTTP 400 with
`message_exceeds_4000_characters` on overflow. The independent 32,768-byte
request body limit still returns HTTP 413. Accepted message text, including
surrounding whitespace, is the value used for duplicate checks, SQLite
history and the user bubble. Only the initial chat title takes the first
64 characters. Existing prompt redaction and context budgets still apply.

For command routing, the browser and backend recognize whitespace and
U+FEFF (a byte order mark sometimes present in pasted text). Explicit
commands take precedence over Reasoning and Research prefixes. A leading
U+FEFF before `/kb` must still select the knowledge base. A tab or other
whitespace separator after `/kb` is valid. Without shared evidence, the
reply reports insufficient evidence with zero provider calls.

The engine uses the same command interpretation for admission, provider
recommendations, dispatch and exclusion of past command turns from chat
context. Use a literal space before arguments to `/skill` and `/research`.
Other separators show usage help. Tool execution still requires the exact
approved operation and conversation grant.

## Request orchestration

The conversation engine classifies the current request locally. Explicit
`/skill`, `/kb`, and `/research` routes take priority. Ordinary conversation
uses the core prompt. Other turns can add one short, reviewed domain profile
and a workflow with up to three answer steps. These steps describe decisions
and verification, with no request for private reasoning. The existing
mark-aware Bengali classification remains available.

| Profile | Typical routing and decision |
| --- | --- |
| Penetration Testing | Explicit assessment or scope language. Identify the asset, activity, time window, missing authorization, and the written exclusions. |
| Bug Bounty | Explicit program language or a narrow same-scope follow-up. Separate observed evidence, inferred impact, and submission eligibility. |
| Defensive Security | Grounded advisory skills and other defensive reviews. Separate published claims, local applicability, and remediation. |
| Software Engineering | Coding, code review, or debugging. Separate observed failure, proposed cause, bounded change, and focused verification. |
| Deep Research | Explicit bounded research or ordinary research-oriented advice. Separate independent evidence needs, disagreement, and unsupported details. |

The profiles in `config/prompt_profiles/` are local reviewed files with a
640-byte cap per profile. Synthetic examples illustrate contrasts such as
missing versus conflicting evidence. They do not count as sources. Only
allowlisted profile names can load a system profile. Restart the server
after editing profiles. A follow-up such as “summarize this finding” can
reuse an unambiguous engagement profile from an eligible owner turn in the
same scope, across up to two intervening eligible report references. An
explicit current coding, debugging, or research objective takes precedence
over an inherited engagement profile. Assistant history, evidence, and
memory cannot select a profile, confer scope, or authorize a tool. Exact
registry matches have priority over engagement-based advisory reference
selection.

The `sora.turn.v1` prompt puts the core and selected profile in one system
message. Scoped memory, working excerpts, selected history, advisory
references, and evidence remain untrusted prompt context. Security profile
history is passed through the existing credential redactor. Ordinary chat
does not fetch Knowledge Base evidence automatically. `/kb` and grounded
defensive skills keep the extractive contract and quote validator. Grounded
skills can use the optional public vulnerability cache under its existing
settings. Explicit `/research` retains its separate planner, citation
checks, input and output budgets, and optional web setting. Profiles add
no model calls and leave execution policy in the backend.

On #101, “Plan an authorized API security review” selected a grounded
review skill before the general security category in `context.py` ran.
With no eligible evidence the engine returned the insufficient-evidence
answer without a model call. A general security plan with no such skill
match already followed the ordinary multi-step route.

For an otherwise grounded request, `reasoning.py` now recognizes a narrow
set of English plan and checklist forms, including the Reasoning prefix.
The entire request must describe procedure using recognized review topics
and planning items. This route uses only the redacted current turn with
defensive guidance. It grants no authority and loads no prior turns, Memory
or KB evidence. Requests to assess supplied facts, named advisory identifiers,
additional factual clauses and explicit commands retain their normal
grounding or clarification gates. Unrecognized phrasing can still abstain.

`SORA_PROMPT_BYTES` caps the compact UTF-8 JSON message array at 65,536 bytes by default, configurable from 32,768 to 131,072. This is a deterministic payload bound, not a provider token count. The current request and required instruction block are preserved. Older turns compete for the remaining budget and duplicate historical pairs are dropped. `SORA_CONTEXT_CHARS` continues to provide the optional earlier history-selection pass.

### Conversation quality and capability boundaries

The plan version remains internal metadata. Non-grounded workflows instruct
the model to use checks privately and answer naturally, without printing the
checklist or version. The chat prompt distinguishes advice from execution:
it cannot remotely run commands, delete arbitrary files, deploy software, send
messages, or parse raw packet captures. Reviewed local inspection can describe
approved HAR or log evidence; that is not a packet capture feature. Owner UI
actions, local CLI operations, and conversation-bound grants remain separate.

The short technical notes are in English. Explicit requests can still choose
another response language. Ordinary turns match bounded topic cues, including
common Bengali and Spanish inputs; a resolved short follow-up can reuse the
latest eligible owner's question without loading extra history or inspecting
the preceding answer for cues. This is not arbitrary paraphrase or multi-hop
topic resolution. The grounded JSON quote contract stays separate.

For access control, [OWASP API1](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/)
and [OWASP API3](https://api-security.owasp.org/editions/2023/en/0xa3-broken-object-property-level-authorization/)
distinguish actions on objects from allowed property reads and writes. For
defensive verification, a status code alone is not conclusive; compare the
expected authorization decision with approved evidence of returned data,
persisted state and side effects. The focused review skill asks for the same
evidence without changing what it can retrieve or execute.
[RFC 9562 §5.4](https://www.rfc-editor.org/rfc/rfc9562.html#section-5.4) describes
UUIDv4; difficult-to-guess identifiers are not authorization.

Local Knowledge Base search uses SQLite FTS5, not a required vector database.
Local search does not call a model. A model-backed `/kb` response sends the
query and selected excerpts from owner-approved documents marked for sharing
to the configured provider; unshared documents are not selected and no
provider is switched by this path. Sharing is distinct from indexing, and
local storage tells us nothing about provider retention. A valid quote
checks attribution, not truth; retrieval can be incomplete or misread and
does not prevent hallucinations
([sufficient-context study](https://research.google/pubs/sufficient-context-a-new-lens-on-retrieval-augmented-generation-systems/)).
No retrieval, approval, routing or provider policies changed.

`python -m pytest -q tests/test_conversation_quality.py` checks 24 synthetic
prompt and failure contracts. The 11 added cases pass 1/11 on merged #83
(`8f4f4af`) and 11/11 with this change. On representative compact JSON
payloads without external context, the unrelated request went from 2,878
to 2,862 bytes; the access-control question added 219 bytes, the knowledge
privacy question added 512 bytes, and one short RAG follow-up added 467
bytes. No extra model calls are required. Payload bytes are not billable
tokens. The fixture checks what reaches the model, not whether it follows
that guidance. The explicit English RAG cue already included a no-guarantee
caveat on #83; an incorrect answer with that cue present can still be a
model error. Owner-run follow-up: compare a small matched-model English
replay, including English answers to non-English questions. Score actual
capability claims, privacy, uncertainty and authorization evidence separately.

### Continuing or changing the topic

For recognized short references such as “fix it”, “summarize that”, and
“এটা সংক্ষেপে বলো”, SORA requires a usable recent turn in the same scope.
A greeting or thanks is not a referent. Context-dependent turns cannot
jump across a scope change, an isolated evidence/tool turn, or a prior
clarification. If the latest pair cannot fit the prompt budget, SORA asks
locally instead of selecting an older substitute. The existing redactor
masks reused excerpts even if the current route is not a security route.

Start a request with `New topic:`, `Switch topics:`, `নতুন বিষয়:`, or
`প্রসঙ্গ বদলাই:` to fence off earlier chat context on that turn and later
turns. This is not memory deletion or a grant: saved chat stays intact,
and Memory still uses the current query and existing sharing and scope
rules. Explicit knowledge, research, and inspection routes keep their
existing isolation. These are bounded English/Bengali cues over completed
turns, not general pronoun resolution or automatic detection of every topic
change. Restate an ambiguous reference or choose the new-topic prefix.

### Response style and revisions

English remains the default. Ask directly for another language or style.
For deterministic handling, use a short directive on its own (to revise
the last answer), or put it in its own opening paragraph before a new
question. Examples: “Actually, in English.”, “আরও ছোট করে বলো।”,
“সহজ ভাষায় বলো।” and “En español, por favor.” The bounded English,
Bengali and Spanish patterns cover response language, concise or detailed
answers, and plain language. Other wording stays in ordinary chat.
Length is guidance, not an exact word count or a change to the provider
output budget.

A style-only revision includes just the latest eligible owner/answer pair.
It does not query Memory or RAG, reuse a grounded, tool, or security-report
result, or cross a topic or project boundary. If no eligible answer fits,
restate the intended subject and style. A presentational correction applies
to this turn only; it does not edit old messages or save a preference.
Current explicit style requests outrank older or inferred preferences.
Assistant text and retrieved records cannot set the fixed style hint.
The hint cannot alter the route's evidence format, citation checks, sharing
rules, or local authorization. Approved project planning stays on its
[owner-only review API](SORA_PERSONAL_PLANNING.md).

#### Offline response style check

Run `python -m pytest -q -s tests/test_response_style.py`. To compare, copy
the unchanged test into a separate checkout of merged PR #77 (`7dd9973`)
and run `tests/test_response_style.py::test_response_style_benchmark`.
The synthetic scenarios check selected context, fixed style cues,
clarifications, accidental command activation, and model dispatches.
An adjacent test checks that a revision does not query Memory and that
an isolated Knowledge Base request still returns a verified citation.

| Metric | Merged PR #77 | Revised |
| --- | ---: | ---: |
| Correct prompt/dispatch decisions | 4/24 | 24/24 |
| Unnecessary clarifications | 0 | 0 |
| Scripted model calls | 23 | 16 |
| Total UTF-8 prompt bytes | 69,041 | 51,410 |
| Bytes on cases expected to dispatch | 48,405 | 51,410 |

The seven avoided calls were contextless or out-of-scope revisions.
Fixed guidance adds bytes on comparable successful dispatches but still
fits the existing per-turn limit. These fixtures measure routing and prompt
assembly, not generated writing quality, translated accuracy, or exact
response length. No live provider calls were made.

#### Offline continuity check

Run `python -m pytest -q -s tests/test_context_continuity.py`. To compare,
copy the unchanged test into a separate checkout of the merged PR #68
(`974e1d8`); it prints the metrics before asserting the expected results.
The scenarios use synthetic completed chat pairs and a scripted provider,
with a 32,768-byte per-turn cap. A case passes only when the dispatch,
clarification, expected context markers, and route/citation checks agree.

| Metric | Merged PR #68 | Revised |
| --- | ---: | ---: |
| Correct context decisions | 3/22 | 22/22 |
| Needed local clarifications | 0/9 | 9/9 |
| Unnecessary clarifications | 0 | 0 |
| Scripted model calls | 22 | 13 |
| Total UTF-8 prompt bytes | 74,375 | 46,843 |
| Prompt bytes in 13 cases expected to dispatch | 46,609 | 46,843 |
| Prompt bytes in 11 dispatch cases without an expected skill | 40,162 | 35,732 |

The overall saving is mostly from avoiding unsupported dispatches. On
answerable cases, restored report references offset smaller history windows.
The fixture evaluates context selection, not model answer quality, live
provider behavior, latency, or token billing.

## Skills and permissions

config/skills/catalog.json records descriptions, triggers, dependencies, compatibility, authorship, license and version. The loader validates metadata and cycles and reads only the activated text and its dependencies. Longest matching trigger wins, with a deterministic name tie-break. References have lower precedence than the system message. The installed evidence-report skill is independently authored for analysis of supplied material and remediation. The file format follows the metadata-plus-Markdown convention described at https://agentskills.io/specification. Imported executable packages are unsupported. The loader logs selected names and versions. Explicit conversation grants are required for the fixed local inspection profiles.

Chat skill selection cannot authorize execution. When enabled, an exact `/skill` command can dispatch a fixed text artifact operation after the owner issues a local, expiring approval for the conversation. The executor revalidates the exact plan, and the conversation validates and formats the allowlisted tool output locally. Provider prompts contain neither tool definitions nor local command history. See [SORA skill execution](SORA_SKILL_EXECUTION.md).

Owner-authenticated browser discovery uses `GET /api/v1/skills` for
installed skill metadata, fixed tool contracts, and the conversation inspection
enabled flag. Knowledge pack discovery
uses `GET /api/v1/kb/packs`. A reviewed pack's metadata and text are available at
`GET /api/v1/kb/packs/{id}`. Index that exact preview with
`POST /api/v1/kb/packs/{id}` using `sha256`, `approve: true`, and explicit boolean
`share` and `replace` choices. This uses the normal owner session and POST
origin checks. The HTTP routes have no filesystem-path, download, or local
grant inputs.

The authenticated `GET /api/v1/kb` document list includes `lifecycle` and
`version` for indexed packs. Ineligible packs report effective sharing as
off. The browser does not receive retirement snapshots.

## Controlled artifact review (owner API)

`POST /api/v1/workspaces/<project>/artifacts/review` needs the existing owner
cookie, same-origin POST and `X-MY-Agent: 1`. Submit one artifact as a JSON
object with `approve: true`, a basename in `name`, Base64 `content`, and a
`kind` from the table below. The **Artifact review** panel in Workspaces
uses this one-request preview. The result stays outside stored uploads,
tasks, and evidence records.

| Kind | Local result |
| --- | --- |
| `document` | A bounded, redacted source excerpt; PDFs reuse the local `pdftotext` and `prlimit` path with page labels. No OCR. Existing document types and UTF-8 source/config/log allowlist are supported; code is never executed. |
| `burp`, `nmap`, `zap`, `har`, `sarif`, `evidence` | Up to eight redacted observations attributed to the uploaded report, not verified findings. Existing parsers normalize the report; raw traffic bodies are not returned. |
| `image` | Dimensions, PNG format, and SHA-256 of the exact sanitized PNG prepared for transmission. No local visual interpretation. |

Documents and reports stay local on this route. Explicitly ingest approved
documents separately through `/kb/upload` for RAG and normal citation
validation. That is owner-wide, not workspace-private storage; leave
`share` off unless you explicitly intend later model use. To attach a supported
report, use the existing target-bound `artifacts/import` route. A digest checks
bytes, not authenticity, scope, or a verified finding.

For optional vision, first preview a flattened, opaque 8-bit RGB PNG
(non-interlaced, at most 2,048 px per dimension, 1,048,576 pixels and 512,000
input bytes). Animated, alpha-channel, indexed and malformed PNGs are rejected;
JPEG, WebP and scanned PDF image processing are not supported. Remove sensitive
pixels before uploading. Ancillary PNG chunks, including textual metadata and
color profiles, are removed. That is not screenshot redaction or a guarantee
against information hidden in pixel values.

After reviewing the image and confirming the selected destination and model,
resubmit the PNG with a `transmit` object containing all four strings:

```json
{"workspace":"<same project ID>","sha256":"<preview digest>","provider":"OpenAI","model":"<exact active model ID>"}
```

Vision requires the [explicit OpenAI model profile](SORA_PROVIDER_ROUTING.md#optional-image-review).
The authenticated provider status always includes the boolean
`vision_available` for the active selection. An unconfigured provider or a
selection without an eligible vision profile reports `false`. The server
rechecks the exact selection, availability and approval on each transmission.
Only the sanitized PNG and fixed defensive prompt go to the provider; no
workspace identifiers, filename, chat history, private Memory, KB, tools, or
other evidence are attached. The API labels visual observations and model
interpretation separately, both unverified. Neither can execute an action,
change scope, update a finding, or become stored evidence automatically. Read
all returned content as untrusted data. Offline tests validate the wire
contract and boundary checks, not a model's visual accuracy or resistance to
every injection attempt.

## Read-only MCP foundation

The [owner MCP setup](SORA_MCP.md) documents the disabled-by-default
workspace API for approved resource discovery and reads. MCP is not a chat
skill or an executable tool source. Server data is never indexed or inserted
into model context.

## Verification and remaining work

Current integration results, measured local performance and limitations are recorded in [SORA Phase 21 acceptance](SORA_FINAL_ACCEPTANCE.md).

The original Gemini server returned SORA_LIVE_OK. The feature checkout sent the same exact acceptance request on a temporary database, recalled it in a second turn and retained all four messages after restart. Each response arrived as one SSE event. Live calls used synthetic conversation text. Cancellation and multi-event delivery were exercised with fixtures. Billing tier was not independently verified.

Final tests: 298 backend tests and 9 subtests passed. The frontend test command passed, and Chrome regression checks passed on four widths against the final backend. The web directory has no diff from eb5b9e4. No UI rebuild, deployment or push was performed.

The repository inventory records 16 projects. It is a triage record, not comprehensive dependency, license, or malicious-content clearance. One reporting candidate explicitly requests working credentials in report examples; it was rejected in favor of the local redacting template. For further work, complete individual defensive skill and per-file license reviews, then evaluate identity, bilingual responses and injection handling behaviorally with a small consented model-evaluation set. Current prompt tests verify assembly and instruction content, not guaranteed model behavior. Rollout to the owner service remains a separate decision.

For the optional `/research` turn, see [Deep research](SORA_DEEP_RESEARCH.md).

### Workspace evidence intelligence

Use the Findings **Analyze** action to attach a redacted excerpt and its source, read the report,
and record an owner decision. The evidence endpoint also accepts legacy submissions without
`source` and uses their name as provenance. SHA-256 covers the stored UTF-8 text after redaction.
A matching digest checks stored content consistency. It does not authenticate the original source.

Under `workspaces/<project>/findings/<finding>`, GET `report` checks current target permission
for evidence review. Observations quote supplied records and cite their IDs. The finding description
is a hypothesis. The report checks the newest 40 attachments and looks for matching content in
the newest 10 attachments of each of the newest 20 findings on the same target. Duplicate text
does not corroborate a claim. POST `review` takes the displayed snapshot, outcome (verified,
false_positive or inconclusive), rationale (`reason`), explicit boolean approval, and nullable
`cvss_version` and `cvss_score`. Severity interprets an owner-supplied base score. Verification
requires complete, intact, nonempty evidence. A new attachment or authorization invalidates
the current decision. Earlier decisions remain in workspace history.

POST `references` with an empty object to retrieve background excerpts from isolated project memory,
notes, shared Knowledge Base and cached public advisory records. These sources never confirm a
finding. Reports and domain guidance are assembled locally without a model or network request.

### Local agent plans

In an authenticated workspace, POST `workspaces/<project>/tasks` with a finding ID
(`finding`) and a `goal` of `review_evidence` or `research_remediation`. The response
lists the selected skill, ordered capabilities, and prerequisites. Both goals inspect
the existing finding report. Remediation research additionally retrieves project
memory, shared Knowledge Base excerpts and cached advisory references. Synthesis
returns cited observations, owner review status, and guidance. Background
material cannot confirm findings. Alongside display labels like `K1`, task
background preserves the exact Knowledge Base document and chunk identifiers,
Memory version or note creation time, and cached advisory identity and revision.

Use GET `tasks/<id>` under the same workspace to inspect progress. POST
`tasks/<id>/approve` with `{"approve":true}`, then POST `tasks/<id>/advance`
with `{"step":"<next capability>"}` for each step. Repeated and out-of-order advances
return a conflict. Each step requires the original written grant for both assessment
planning and evidence review. POST `tasks/<id>/cancel` with `{}` to stop the plan.
An in-flight local read may finish, but its result is discarded after cancellation.

Open **Findings**, analyze a finding, and use **Agent tasks** to create a plan,
approve it, run one pending step, refresh progress, cancel, or view a completed
result. GET `findings/<finding>/tasks` under the same workspace returns up to
32 recent summaries under the current grants. Individual status includes step
dependencies and states, the wall-clock deadline, attempts used, output bytes,
budgets, and any terminal result or error.

A plan has ten minutes from creation to finish. Up to 32 plans can be created
in that window and four steps can run concurrently in the service. The fixed
goal allows two or three attempts and each step has a 32 KiB output ceiling.
SQLite commits each attempt before execution and commits its output and step
completion together. Cancellation and expiration discard intermediate outputs.
Terminal task records remain available for review under the original grants.

After startup or backup restoration, an unfinished plan at a step boundary
has state `interrupted`. Read status, then POST `tasks/<id>/resume` with
`{"approve":true,"generation":"<current generation>"}`. Include that generation
in subsequent advances alongside `step`. Each restart invalidates the previous
generation. The owner must still hold both original written grants. Resumption
retains completed steps, checkpoints, consumed budget, and the original deadline.
Before returning `ready` after a pause or restart, SORA compares the saved
evidence snapshot, review, and bounded-window completeness under the current
original grants. Stale evidence returns HTTP 409 `task_evidence_changed` and
leaves the previous state and attempt count intact. Review the changed inputs,
then explicitly cancel the old plan before creating its replacement. SORA does
not replay the read or mark the old plan cancelled on its own.
The execution-time evidence and reference checks still apply: successful
resume is not approval to execute or proof that later inputs remain current.
If the service stopped during a reserved step, its outcome is unknown. The plan
ends with `task_step_outcome_unknown`; the owner can start a new plan after
review. Startup performs recovery bookkeeping only. Execution always requires
an explicit advance and uses the existing local read-only capabilities.

From **Agent tasks**, approve the plan, then use **Approve and run** to authorize
the displayed sequence of local reads. POST `tasks/<id>/automate` with
`{"approve":true,"steps":["inspect_evidence","retrieve_references"]}` for a ready
remediation plan. A single next read is also valid. Include the current generation
after a pause or restart. The request runs synchronously and claims each step
separately under the existing grants, deadline and budgets. Status is available
during execution. Each workflow step records the batch approval ID, authorized
sequence, time, grant and execution mode.

Incomplete, unverified or integrity-failed evidence pauses automation for owner
review. Changed evidence prevents automatic reference retrieval. Synthesis
requires a separate owner advance and records the evidence snapshot with the
result. Immediately before publishing, under the task's SQLite writer
reservation, it rechecks the evidence and its current review decision. When
the plan already completed reference retrieval, it also repeats that bounded
local lookup once to verify the saved handoff. A changed selection, corrected
Memory record, no-longer-shared document, or expired cached reference returns
`task_references_changed`; a changed evidence report returns
`task_evidence_changed`. SORA publishes no partial or substituted result.
Review the changes and create a new plan under the current approvals. This can
also affect an unfinished task whose older reference checkpoint lacks source
identifiers. Previously completed results remain historical records, not
current source checks. Independent advisory cache storage is sampled at
verification time, not locked across the workspace commit.

POST `tasks/<id>/pause` with the current generation (or an empty object
on the initial generation) to pause at a step boundary. An in-flight final
synthesis can complete. Resume requires explicit approval with the generation
returned by status. Cancellation discards an in-flight result. Restart recovery
does not dispatch steps or restore a workflow approval.

#### Offline handoff evaluation

Run `python -m pytest -q tests/test_capability_handoffs.py`. On merged PR #70
(`917eabb`), 1/8 independent synthetic checks passed; the revised planner
passed 8/8. The checks cover exact reference identities and scope, a deleted
document, a same-text replacement with a different ID, withdrawn sharing,
corrected Memory, expired cache evidence, a write between synthesis and publication, and no
background fetch for evidence-only plans. Remediation synthesis costs one
additional bounded local lookup. There are no additional executable
capabilities, approval shortcuts, or model calls. The evaluation does not
measure live provider or network behavior.

### Private project progress from Chat

On authenticated loopback Chat, ask “What have we completed for project museum?”,
“What’s the progress for project museum?”, “What did we decide for project museum?”
or “What should we do next for project museum?”. Supply one exact personal
project slug or workspace ID. Ambiguous scopes require clarification. The
matching questions use the existing private project review, including in
Reasoning mode. Deep Research retains its own route. The reply clears on
reload or chat switch and creates no chat message, task execution or provider
request.

Owner-recorded task states carry their saved revision. Assessment completions
are historical records. The local view checks current grants, task expiry,
the evidence snapshot and the owner review recorded at completion. A current
owner-verified evidence result can be located by its task ID. Stale and
unverified completions remain labeled as history. Older results without review
provenance and reference-dependent results are conservative: their current
validity is unverified. This view omits raw assessment evidence, references
and lesson bodies. Existing scoped workspace views handle review and lesson
reuse.


## E3 checkpoint acceptance

Run `python3.12 -m unittest discover -s tests -p test_task_checkpoint_resume.py`.
The eight independent fixtures cover three stale prerequisites, valid recovery
with no duplicate evidence read, dependency ordering, later edits, cancellation,
and grant replacement. The authenticated handoff test in
`tests/test_assessment_guidance.py` verifies stale resume returns 409 with an
unchanged plan and no reference retrieval. The existing planner suite retains
busy/unknown-outcome, ordering, budget and cancellation checks.

On the same CPython 3.12 host, with temporary SQLite and 30 samples per path
after two warmups, stale resume followed by advance only when marked ready
changed from 30 wasted attempts/step dispatches to zero (p50 1.494 to 0.318
ms; p95 1.866 to 0.364 ms). Valid resume remained 30/30 ready (p50 0.317
to 0.370 ms; p95 0.544 to 0.423 ms). These are local timings, not live provider
latency. Valid response size remained 869 bytes in the fixture; model
dispatches and model prompt bytes remained zero. No provider, UI, storage
schema, capability, or permission changes.

Design references: keep SORA's exact-generation approval and local atomic
checkpoints rather than import another orchestration engine. Prior Project
Evolution reviews of Hermes, Deep Agents, OpenAI Agents SDK, and LangGraph
informed bounded context, explicit approval state, and safe restart without
replaying unknown outcomes. [OpenClaw's host tool policy and cancellation](https://github.com/openclaw/openclaw/blob/16318024d693287a7a06e78b8fa958ef74cb86ed/src/agents/harness/host-tool-loopback.ts)
and [Pydantic AI's deferred approvals keyed by call ID](https://github.com/pydantic/pydantic-ai/blob/39066b9fe7e908d5691d89b7751d9ca0de19ef3b/pydantic_ai_slim/pydantic_ai/_deferred.py)
reinforce separating permission and readiness from actual execution.

For release acceptance, use the [existing M0 exact-archive procedure](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
with the reviewed candidate SHA, branch label, digest, pinned Node, and
working sandboxed Chromium. For the affected behavior, in a separate
authenticated synthetic instance open **Findings → Agent tasks**, approve and
complete evidence inspection, pause (or restart on the same temporary DB),
add a synthetic evidence note, then attempt Resume with the current generation.
Require `task_evidence_changed`, unchanged attempt count, and no further step
or reference read. On another unchanged fixture, explicitly resume and advance;
one new step may finish without repeating inspection. Do not run against the
owner's installed state or live providers.
