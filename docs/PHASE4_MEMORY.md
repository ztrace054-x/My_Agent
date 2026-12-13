# SORA owner memory

Conversation history remains in chats and messages. The engine builds a bounded working context for each turn. Durable memories are separate. Personal entries belong to Saad and have an empty project scope. Project entries describe a named project. Use the UUID of an existing
security workspace to attach private project memory. Workspace UUID records
stay local even when a legacy share flag is present. Decision and task entries
require a project and can capture rationale, blockers or next steps. Preferences
and goals use their own categories and can be personal or tied to a named project.
Use a stable topic for each and revise it rather than keeping conflicting copies.
No transcript is promoted automatically.

## Owner interface

In the signed-in loopback UI, open **Memory** in chat. Use **New memory**,
**Review as memory** on an owner message, or type `/remember` followed by the
facts in the composer. The composer can also recognize explicit requests such
as “Please remember that …”. These stay on the local Memory route. Eligible
requests can save directly when automatic capture is enabled. For a manual
save, review one non-sensitive fact or procedure, choose a category and
scope, and confirm the content and stable topic slug before saving. The optional sharing checkbox starts unchecked even on revisions.
Cloud turns still require the usual provider-context approval.

To review or update saved entries, enter the exact project slug or leave the
scope blank for personal memory. Inspect the provenance, revision, sharing,
and expiry. Edit using the displayed revision. Duplicate topics and content
are rejected in scope. If a revision changed, reload before editing. An
expired entry can be reviewed, given a new expiry, or have its expiry cleared.
UI writes use `owner-ui` provenance. Security workspace memory and inferred
or planning restrictions retain their existing boundaries. Private planning
and approved lessons keep their existing paths. UI memory management is
available on the authenticated loopback server.

From the checkout, use the local Python module. The CLI defaults to the same MY_AGENT_DB setting and default SQLite path as the server. Supply --db PATH before the subcommand to target a different existing SORA database. It requires the current OS account to own the database, owner-only file permissions, and an owner-controlled parent directory. The single-owner CLI fixes the owner to saad; callers cannot choose another owner. This trusts processes running as that OS user.

    python -m app.conversation.memory_cli create decision sqlite-engine --project my_agent --confirm --share-with-model
    python -m app.conversation.memory_cli create preference answer-format --confirm
    python -m app.conversation.memory_cli create goal milestone --project my_agent --confirm
    python -m app.conversation.memory_cli create preference draft-style --inferred --confirm
    python -m app.conversation.memory_cli list
    python -m app.conversation.memory_cli search SQLite --project my_agent --category decision --limit 5
    python -m app.conversation.memory_cli view ID
    python -m app.conversation.memory_cli history ID --limit 10
    python -m app.conversation.memory_cli update ID --version 1 --confirm --share-with-model
    python -m app.conversation.memory_cli feedback personal release-format --confirm
    python -m app.conversation.memory_cli feedback-update ID --version 1 --confirm
    python -m app.conversation.memory_cli delete --id ID --confirm
    python -m app.conversation.memory_cli delete --category personal --confirm
    python -m app.conversation.memory_cli delete --project my_agent --confirm

Create, update, and feedback prompt privately for owner-written content.
Use feedback to record a reviewed correction or preference. Use
feedback-update to revise an existing version. Both require confirmation
and record `owner-feedback` provenance and a distinct audit operation. Use a short stable topic slug per fact or decision. Conflicting topics and equivalent normalized content are rejected within scope. To correct a fact, inspect its current version then update it explicitly. Omit --share-with-model to keep a record local, including on update. A future ISO timestamp with timezone can be supplied via `--expires`.
Updates preserve expiry by default; use `--clear-expiry` to remove it
explicitly. Owner listing, viewing, and revision history include expired records
so the owner can inspect or delete them. Search and model retrieval exclude
them.

`--inferred` saves an owner-reviewed hypothesis, not an instruction. It is
available only for a private personal preference and never reaches a model.
An update preserves inferred provenance unless the owner explicitly uses
`--explicit` to confirm the content as their own stated preference.
Sharing still requires its own flag; model dispatch still requires the
normal provider consent. A preference or decision never authorizes tools,
changes a policy, or outranks the current request.

## SQLite and privacy

An additive, transactional schema initializer creates owner_memories, memory_terms and memory_audit when an updated server first opens its database or the owner first invokes the CLI. Existing conversation rows are not converted. The CLI initializes only the memory tables and does not interrupt live conversation streams. Each memory has a UUID, owner, project, category, topic, normalized and display text, sharing consent, direct-owner source, creation/update timestamps, optional expiry and version. Owner-entered records distinguish an explicit statement (`owner-cli`, `owner-feedback`, or `owner-ui`) from a locally reviewed hypothesis (`owner-inference`).
There is no automatic inference or confidence scoring. The term index
enables local exact-word lookup, retaining Bengali combining marks. The first updated server or CLI run rebuilds legacy terms without changing memory text or audit records; subsequent starts skip the rebuild. Index entries are replaced on correction and cascade on deletion. No retrieval cache or remote index exists. The existing audit table now links new create/update events to the current
record and records the revision, time, operation and source. The local
`history ID` view is capped at 30 events and contains no previous text.
Legacy aggregate events remain unlinked; this is not historical reconstruction
or rollback. An approved deletion also removes the linked history, leaving
only the aggregate deletion event without a memory identifier. Timing logs contain elapsed time and result counts only.

Use a private terminal for management; search arguments and printed results may be visible to the local OS or terminal history. Secret checks reject credential indicators, common key formats, embedded credentials, and long opaque strings. No pattern filter can identify every arbitrary secret. Store only reviewed, non-secret facts. There is no document import path. Tool output and model suggestions cannot write memory. With automatic capture
off, save a reviewed draft in the local Memory panel or confirm it through
the CLI. Opting in also allows eligible owner statements to create private
`owner-auto` records.

When asked to remember something across chats, SORA is instructed to
explain the local review and sharing steps. For recall without a matching approved record in the prompt,
it should report that turn’s result without diagnosing a disabled feature.

To delete, first list or search the relevant scope, confirm the exact ID or category/project, and run the matching delete command. Logical deletion and term removal occur together with SQLite secure_delete enabled. Backups, filesystem snapshots, SQLite journals, any earlier model requests, and replies already stored in conversation history have separate retention. Removing the primary memory does not erase them; manage retained copies separately. No owner backups or chats were deleted in this milestone.

## Request assembly and limits

The engine looks up terms from the latest user message. `MY_AGENT` selects the
`my_agent` scope and `@project:slug` selects a named scope. A request with
multiple different explicit selectors suppresses memory retrieval. Without
a scope selector, only personal memory is eligible. Owner, scope, unexpired
status, and explicit sharing apply before retrieval and local concept scoring.
The engine combines exact-term and local concept ranks, favoring lexical
matches. A project label alone is not a content match for prompt Memory.
The existing retrieval path recognizes a bounded set of English, Bengali,
and Spanish inventory requests. For example: “What are my goals?”,
“আমার পছন্দগুলো কী?”, and “¿Cuáles son nuestras decisiones? @project:cedar”.
Each retrieves active, approved-for-sharing records of the requested type in
the exact current scope. It uses the same record and byte budgets, does not
search Knowledge Base, and does not add a model call. Without sharing, use
the owner-local CLI; for active goals in a named scope, use
`search "" --category goal --project my_agent`.
There are no external embedding requests.

By default, memory supplies up to three whole records within 1,200 UTF-8
bytes of serialized memory data. The historical environment names are
`SORA_MEMORY_LIMIT` (0–30) and `SORA_MEMORY_CHARS` (0–8,000, now measured in
bytes). Zero disables injection. A record repeated in selected history is
suppressed. Each included record carries its ID, version, source, update time,
and expiry. It reaches the provider as labeled untrusted user-role data.
The existing provider-context approval still applies to cloud requests.

For ordinary chat, the prompt also keeps recent complete turns that fit the
overall byte budget. When older turns are omitted, spare space can hold up to
four relevant complete sentences from earlier owner messages, capped at
1,200 serialized bytes. These working records carry a source message ID and
timestamp and prioritize decisions and constraints. The engine keeps them
ephemeral and skips sentences that would be altered by credential redaction.
Earlier turns from a different or ambiguous scope and prior skill or evidence
turns are excluded from ordinary prompt history. The current request remains
intact.

These controls keep models, tools and retrieved material outside the
persistent write path. Ordinary owner statements are eligible for private
capture only after the owner opts in on loopback. Topic uniqueness, version checks, and expiry keep
reviewed records manageable. Treat memory and excerpts as context, never as
authorization.

## Offline personal-context evaluation

Run `python -m pytest -q -s tests/test_personal_context.py`. With the same
seeded records, exact context selection went from **2/12 on merged PR #71**
(`0a69fdb`) to **12/12**. The fixture includes typed multilingual requests,
distractors, expired and private records, accidental sharing flags, and scope
boundaries. Serialized Memory across the 12 requests rose from 1,711 to
2,397 bytes because previously missing relevant records were supplied; the
per-turn limits are unchanged. Retrieval runs with no model calls. A separate
chat test verifies one existing scripted call for an answerable request.
These synthetic checks do not measure live answer quality or broad phrasing
coverage.

## Historical Phase 4 performance

An isolated synthetic database with 500 shareable project records was queried 200 times with the three-record, 1,200-character defaults. Local retrieval and serialization measured 3.707 ms median and 5.216 ms p95; the final block was 546 characters. This is a local microbenchmark, not a Gemini latency or cost result. Recommended Phase 5 evaluation: measure relevance, false matches, consent and deletion behavior on an owner-reviewed example set before broadening retrieval. No new provider, embedding API or production rollout is required for this test.

## Delivery verification

The complete backend suite passed 318 tests and 9 subtests in 46.67 seconds. One opt-in live Gemini test was skipped. Both frontend tests and the isolated Chrome regression suite passed at four viewport widths. The provider contract fixture observed one upstream request with a relevant consented memory, one system message, and the original user question. Telemetry matched the actual payload sizes. No live Gemini inference was used.

The migration was rehearsed on a restored copy of the owner database: all 7 chats, 18 messages and 18 events matched before and after, and SQLite integrity_check returned ok. The verified Git bundle and consistent SQLite backup are in work/phase4-backup in the workspace. No production migration, restart, deployment or push was performed.

Changed files: app/conversation/{engine,instructions,providers,store,memory,memory_cli}.py, tests/test_conversation_engine.py, tests/test_owner_memory.py, docs/PHASE4_MEMORY.md.

## Private project planning

Use the [owner project review API](SORA_PERSONAL_PLANNING.md) for current
project goals, decisions, task progress and advisory next actions. Explicit
task or goal progress and deadlines are optional metadata on existing private
Memory records. Records with this metadata cannot be shared with providers.

## Local conversational memory

Automatic capture starts off. Enable or disable it in **Memory** on the
authenticated loopback UI. With it on, SORA can save clear owner statements
such as “I prefer concise summaries” or “For project Cedar Ridge, the
objective is to document the calibration process.” Explicit `/remember`
requests can save directly without a chat turn, including a three-line
Project / Objective / Constraint note. When retention is disabled
or a statement needs review, the existing editor remains available, with
fields prefilled when the wording supports them.

Automatic records expire after 90 days and stay private. Eligible retries
do not renew expiry or create duplicates. Conflicting values for a typed
topic require review; an explicit “Correction:” can revise a matching
private automatic record. Existing manual/shared records and security
workspace or planning records keep their existing controls. Credential
and sensitive patterns, transient facts and claimed verification are
ineligible for automatic retention. Use verified workspace lessons for
reviewed experiences; a claim in a chat never becomes verified evidence.

Use “What are my saved preferences?”, `/recall`, or “What do you remember
about …?” for local retrieval
without a provider call. “What do you remember about me?” lists current
personal records within the local recall limit. Recall appears in the chat
view and clears when switching chats or reloading; it does not create a
saved conversation turn or enter provider context. An exact known project name can establish scope
without a tag. Conflicting project names suppress retrieval. Ordinary
provider-backed replies still use only eligible shared records, within
the existing budgets and consent. The Memory panel retains owner review,
revision, sharing and confirmed deletion. The focused assessment view
looks up private lessons through the existing target, authorization,
freshness and evidence checks. It does not add lessons to chat prompts.

### Natural requests and project profiles

Try “Could you please remember my fictional project is called Coral Finch,
its programming language is Python, its budget is $500, and its objective
is to sort books.” In another chat ask “What do you remember about Coral
Finch?” or “Coral Finch সম্পর্কে কী মনে আছে?” Mixed-language fields work
too, for example “মনে রাখো আমার প্রজেক্টের নাম Tulip, ভাষা Python, বাজেট
৫০০ টাকা, লক্ষ্য বই সাজানো।” Use a Latin project name convertible to the
existing slug (up to five words). Separate labeled clauses with commas or
periods. Use plain amounts or one thousands separator for budgets. An objective, constraint,
language and budget can share one project-context revision. At least two
distinct fields are required for this profile format. Corrections replace
the profile, so repeat all intended fields after “Remember Correction:”.
Review an incomplete or ambiguous draft before saving. Check the entire
scope and topic in the editor. A saved memory is an owner statement.

Other examples include “Remember my preferred editor is Vim”, “আমার লক্ষ্য
বই লেখা, মনে রেখো।” and “Save to memory: For project Linden, we decided
to use SQLite.” A recognized veto such as “don't save this” stops the local
request. It does not delete earlier records. Use confirmed deletion for that.
The loopback chat endpoint refuses misrouted remember requests. With capture
off, eligible requests open the existing editor. With consent on, successful
saves, duplicates and private corrections have distinct messages. Conflicts
and expired matches need review. Rejected input remains in the composer.
Automatic capture considers direct owner chat only. Existing chat history
and approved provider processing still apply to ordinary turns, including
the original statement. Use explicit local commands for private details.
Pattern filters cannot reliably identify every secret, quotation, temporary
condition or meaning. Never submit secrets. Unrecognized wording can enter
ordinary chat. Check Memory before relying on a save.

### Local project recall

Ask “What are the saved requirements for my Swift Lake project?” or
“Tell me the programming language and budget of Swift Lake.” A project
summary prioritizes the current profile over recent notes. A field request
uses the requested fields as search terms. Matching records are shown
verbatim, so a response may include other fields from the same profile.
Unknown or ambiguous named profiles should be clarified with an exact slug.

On #104 the long ATLAS question found the right scope but searched the
surrounding instructions as keywords. Three other phrasings went through
ordinary chat. The local UI now recognizes bounded English requests for
saved project information. Only local recall normalizes their framing.
Provider searches keep their existing relevance and sharing checks.

Local memory responses appear in the current chat view. Switching chats
or reloading clears them. Stored history remains historical, including
earlier failures. Ask again to check the current eligible record.
Reproduce with the [six prompts](../tests/fixtures/atlas-recall.txt) after
saving the ATLAS fixture. Each fresh chat should show all four fields
without a model call or persisted message.

### Multiline project requests

With automatic capture on, try this in the signed-in loopback composer.

```text
Please remember the following project profile:
Project name: Swift Lake
Preferred programming language: Rust
Project budget: $275
Primary objective: Offline document organization.

Please confirm it was saved.
```

Ask “What do you remember about Swift Lake?” in a new chat. Enter and
Send use the same local route. The server checks the whole request for
retention refusals, sensitive content and quoted instructions before
removing recognized introductory and confirmation lines. Use one labeled
field per line. Unknown trailing tasks and conflicting fields require
review. The four fields are stored together. English is the primary
language for new examples and evaluation. Existing Bengali and mixed
requests remain supported.

A save, correction or duplicate shows the revision after a separate read
of the committed record. Check **Memory** before retrying if storage could
not be verified. Disabled capture and conflicts open the review editor.
Rejection leaves the draft available. Switching chats preserves unsent
drafts by conversation in the current tab, including one new-chat draft.
Reloading or ending the session discards those drafts. Local requests
leave the selected chat and its saved history unchanged.

On #103, the [reported ATLAS request](../tests/fixtures/atlas-memory.txt)
failed because “document” was excluded anywhere and the profile grammar
did not accept the framing or field labels. The installed code also
cleared drafts on navigation. The isolated reproduction showed no automatic
history switch. Run `tests/test_memory_profiles.py` for commit, restart
and rejection coverage and the [browser gate](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
for disconnected submission and history checks.

### Offline comparison against #102

Use the synthetic labels in [test_adaptive_memory.py](../tests/test_adaptive_memory.py).
The same ten positive cases ran against both revisions. Count command matches
in the compiled composer helper. Route matched cases to memory/remember
and unmatched cases to ordinary chat with a scripted adapter and fresh
authenticated store per case. Separately score exact scope, topic and full
content on the explicit route. Reopen each database and recall the named
project or personal inventory. Use a fresh opted-in database for each of
the 22 negative statements.

| Measurement | #102 | Candidate |
| --- | ---: | ---: |
| Composer recognition | 2/10 | 10/10 |
| Exact extraction | 2/10 | 10/10 |
| Correct returned records / returned | 2/2 | 10/10 |
| Positive cases recalled after reopen | 2/10 | 10/10 |
| Unwanted automatic saves | 13/22 | 0/22 |
| Scripted dispatches for explicit requests | 8 | 0 |
| Total compact JSON message bytes sent to adapters, UTF-8 | 27,354 | 0 |
| Private Memory bytes injected | 0 | 0 |

Precision held on this small set. Coverage improved. The cases are
hand-labeled regression fixtures. They do not estimate performance on
unseen requests. A separate follow-up set checks polite questions, grouped
amounts, malformed scopes, extra sensitive fields and retention refusals.
The measurements above exclude these follow-up cases.
The existing temporal test passed all 11 cases on each revision. Across
220 lookups per run, median / p95 latency was 1.24 / 2.53 ms on #102
and 1.72 / 3.19 ms on the candidate under concurrent test load. These
single runs do not establish a speed change. Both packed 282 bytes for
the shared positive control and zero automatic memory bytes for providers.

Additional tests exercise conflicting corrections, disabled capture, stale
records, approval, private context, project isolation and deletion.

### Independent review on the #102 branch

The separate review fixtures in `tests/test_adaptive_memory.py` cover 12
explicit requests and three direct statements across English, Bengali
and mixed input. On `2025593` the composer recognized 11/12 requests.
One Bengali spelling used a different Unicode representation. Of 41
negative cases, 15 produced unwanted saves on each path. These included
indirect refusals, uncertain consent, sensitive details and two ambiguous
project profiles. Four additional refusal variants also failed separately.

The revised composer and server normalize equivalent Bengali spellings.
All 12 explicit requests and three opted-in statements returned the exact
scope, topic and content after reopening storage. Neither path retained
any of the 41 negatives or four follow-ups. These are regression cases
after correction. They cannot establish accuracy on arbitrary new wording.

The write transaction rechecks expiry before revising a private automatic
record. A simulated audit failure rolled back the profile and its search
terms together. The response required review. If an acknowledgment is
missing, check Memory before retrying. A recognized refusal such as
“মনে রাখার দরকার নেই” prevents a new save and leaves the draft intact.

### Reviewed experience and future knowledge

Keep process guidance in [approved lessons](SORA_SECURITY_WORKSPACES.md).
For a reviewed defensive assessment, record the redacted debugging observation,
the remediation decision and the check that established the result. Tie it
to the exact finding, owner review and evidence snapshot. Reuse only within
the current authorized project and target before expiry, with the same skill
version. Record a general coding preference separately as owner memory.
A preference cannot verify a finding or grant an operation. The existing
lesson editor and review controls covered this workflow in offline tests.

For a future corpus, pilot one reviewed note per subject covering software
engineering, AI engineering, secure coding, defensive cybersecurity and
official tool documentation. Use upstream publisher pages and pinned
versions. Before copying, record license terms, redistribution and excerpt
rights, attribution, reviewer and source URL. Exclude uncertain rights.
Review redacted text for secrets, personal data, embedded directives and
unsafe procedures. Deduplicate by digest and compare near-duplicate passages
and conflicting versions manually. Use the existing pack catalog, publisher
allowlist, review dates, checksums, owner approval and local KB chunk index.
Keep sharing off by default. Recheck on releases and before expiry. Retire
superseded notes and confirm stale text no longer appears.

Evaluate candidate retrieval, packed evidence and validated quotes separately
on English, Bengali and mixed queries with required facts, conflicting versions,
abstentions and private canaries. Compare precision, coverage, bytes, latency
and calls before expanding. RAG supplies retrieved evidence at answer time.
This proposal does not train a model or change weights.
