# SORA handoff

For release tasks, consult the [release candidate and owner handoff](SORA_RELEASE_ACCEPTANCE.md) for the verified #114 artifact, historical #81 evidence, and pending acceptance gates.

SORA (MY_AGENT) is a personal AI agent for a single owner.
Its browser workspace streams model replies and stores conversations, owner memory, and knowledge in local SQLite.
It supports document-grounded answers and [checksum-bound local artifact inspection](SORA_SKILL_EXECUTION.md#approved-artifact-inspection) alongside the original offline review workflows.
For authorized bug bounty scope review and redacted reporting, see [the owner workflow](BUG_BOUNTY_WORKFLOW.md).
For text-only, evidence-grounded application security reviews, see [specialized defensive reviews](SORA_SKILL_EXECUTION.md#specialized-defensive-reviews).
For opt-in background notes, see [cybersecurity knowledge packs](SORA_KNOWLEDGE_PACKS.md).

Use [defensive assessment guidance](SORA_SECURITY_WORKSPACES.md#defensive-assessment-guidance) to review recorded coverage for an authorized target.
Use [local report exports](SORA_SECURITY_WORKSPACES.md#local-report-exports) for owner-approved Markdown and JSON.
Use [owner-approved assessment lessons](SORA_SECURITY_WORKSPACES.md#owner-approved-assessment-lessons) to retrieve private guidance from reviewed evidence.

The custom UI exposes skills and previously granted inspections in chat help,
pack previews and indexing in Knowledge Base, target guidance and exports in
Workspaces, and private lesson revisions in finding Analysis. Local inspection
plans and grants remain CLI operations.

## Repository map

- `.github/` — backend CI and release validation.
- `app/` — Python conversation service, providers, and offline review workflows.
- `config/` — SORA instructions, skill definitions, and example review inputs.
- `deploy/` — private VPS deployment, provisioning, and operations.
- `docs/` — architecture, phase reports, and runbooks.
- `scripts/` — build, verification, and provider diagnostics.
- `tests/` — Python regression and acceptance tests.
- `verification/` — offline release acceptance tooling and evidence.
- `web/` — browser app source, shipped assets, and frontend QA.

## Run locally

Use Python 3.12 on Linux x86-64 for the locked test environment. In a fresh worktree, set it up from the repo root. Reuse an existing working virtual environment when available.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes --only-binary=:all: -r requirements-linux-cp312.lock
```

For a fresh local instance, choose an unused database path in an owner-private directory and set `MY_AGENT_DB` to it. Initialize the owner once with `python -m app.conversation.auth init` in the same environment. See [owner authentication](SORA_OWNER_AUTH.md) and the [SQLite data model](DATA_MODEL.md).

- Backend and bundled web UI — run `python3 -m app.conversation.server` from the repo root and open <http://127.0.0.1:8001>.
- With no provider key, see [offline workflows](SORA_OPERATIONS.md#work-without-a-model-provider). Owner authentication and normal operation approvals still apply.
- Web launcher — `python3 web/serve.py` starts the same server. Use one launcher per instance. The bundled UI needs no Node installation.
- Quick frontend build after editing UI source — `(cd web && npm run build)` with Node 24.22.3. It regenerates `web/dist/`.

## Tests

From the repo root, run the affected tests in the locked environment. For a conversation engine change:

```sh
python -m pytest -q tests/test_conversation_engine.py
```

The [CI workflow](../.github/workflows/backend-tests.yml) runs backend regression and frontend checks on PRs to `main` and pushes to `main`. Backend CI runs `python -m pytest -q -ra tests` with live provider tests disabled. Frontend CI rebuilds from a clean `web/dist/`, checks that the output matches the committed assets, and runs `npm test` against the rebuilt bundle. Locally, use `(cd web && npm run build && npm test)` after changing frontend source. Leave the full backend suite to CI for routine PRs.

The [agent evaluation guide](SORA_AGENT_EVALUATION.md#practical-evaluation-after-pr-66) records the PR #66 offline results and the pending owner-run Gemini check. The [continuity check](SORA_BACKEND.md#offline-continuity-check) covers local follow-up resolution and history fences. See [response style revisions](SORA_BACKEND.md#response-style-and-revisions) for per-turn language and length guidance.

SORA replies in English by default; the owner runs `python3 scripts/gemini_smoke.py` with a privately configured Gemini key.

TITAN I adds [offline coding diagnosis scoring](SORA_AGENT_EVALUATION.md#titan-i-offline-coding-diagnoses). Supplied answers and exact code quotation checks are not live model-quality evidence.

TITAN II tracks original mapped code line edges separately from line numbers and digests. Existing indexed code keeps its known locations; completeness is unknown until an explicitly approved replacement records boundary metadata. Multi-document excerpts do not establish independent corroboration.

## Provider setup

Gemini is the server default when `MY_AGENT_PROVIDER` is unset. Set `MY_AGENT_PROVIDER=Gemini` to select it explicitly. The owner supplies `GEMINI_API_KEY` privately to the backend process. `MY_AGENT_MODEL` defaults to `gemini-2.5-flash` for Gemini. Restart after changing server configuration. See [Gemini setup](GEMINI.md).

OpenAI and Anthropic are separately opt-in. See the [controlled paid-provider activation guide](SORA_PAID_PROVIDER_ACTIVATION.md). No API key or live call is needed for offline verification. The managed VPS preflight remains Gemini-only. Select **Offline** for local commands without provider transmission.

The chat header lets the owner switch between configured providers and models. The selection is held in memory and resets to the server configuration on restart. See [provider recommendations and budgets](SORA_PROVIDER_ROUTING.md) for the optional local preview and model profile limits.

## SORA phases

These entries use SORA's phase numbering. The root README also records the older offline MY_AGENT milestones.

1. UI redesign and persistent chat management ([notes](PHASE1_UI.md)).
2. Usage telemetry for provider attempts, streaming, and latency ([notes](PHASE2_USAGE.md)).
3. Context budgeting, task classification, and authentication cooldown ([notes](PHASE3_CONTEXT.md)).
4. Owner-controlled persistent memory and scoped retrieval ([notes](PHASE4_MEMORY.md)).
5. Owner-approved local knowledge base and document-grounded retrieval ([notes](PHASE5_KNOWLEDGE.md)).
6. Evidence verification, excerpt validation, and retrieval readiness ([notes](PHASE6_EVIDENCE.md)).
7. Advisory skill selection, scope guidance, and redacted evidence reports (`9c9826e`, `1c08196`).
8. Phase 8 label unverified in the available SORA milestone docs and main history.
9. Locked backend regression CI before the Phase 10 auth rollout (`72bf7a0`; phase number inferred from sequence).
10. Single-owner authentication and session cleanup ([notes](SORA_OWNER_AUTH.md)).
11. Verified quiesced SQLite backup and restore ([runbook](SORA_BACKUP_RESTORE.md)).
12. Conversation-service operational reliability ([runbook](SORA_OPERATIONS.md)).
13. Request and CI security hardening ([notes](SORA_SECURITY_HARDENING.md)).
14. Private VPS deployment readiness ([runbook](SORA_VPS_DEPLOYMENT.md)).
15. Continuous operation, monitoring, and scheduled backups ([runbook](SORA_24_7_OPERATIONS.md)).
16. Controlled VPS provisioning, upgrade, and rollback ([runbook](SORA_VPS_PROVISIONING.md)).
17. Reproducible and verified release candidates ([notes](SORA_RELEASE_ENGINEERING.md)).
18. Broader document ingestion and offline hybrid retrieval ([notes](PHASE5_KNOWLEDGE.md)).
19. Owner-approved skill execution ([notes](SORA_SKILL_EXECUTION.md)).
20. Reasoning orchestration, bounded prompts, and approved conversation tools ([notes](SORA_BACKEND.md)).
21. Deterministic end-to-end acceptance and citation boundary checks ([report](SORA_FINAL_ACCEPTANCE.md)).

## After Phase 21

- Gemini became the default server provider (#15).
- The owner can search and manage Knowledge Base documents in the web UI (#17).
- The owner can switch providers and models from the chat header ([PR #18](https://github.com/ztrace054-x/My_Agent/pull/18)).
- The deployment test waits for the private proxy socket permissions before probing readiness (#19).
- A standalone owner-run Gemini smoke check is available (#20).
- Git ignores local backups and rotated logs (#21).
- The SQLite data model and session handoff are documented (#22, #23).
- Deep research runs through `/research` or the composer toggle, with streamed progress, cited excerpts from the approved Knowledge Base, and optional English Wikipedia search. See [Deep research](SORA_DEEP_RESEARCH.md).
- Owner-approved, keyless lookups for Crossref DOI records, npm versions,
  Open-Meteo current weather and Frankfurter reference rates are available
  through Chat previews and the [Public intelligence API](SORA_PUBLIC_INTELLIGENCE.md).
- Bengali memory and Knowledge Base searches preserve combining marks; startup reindexes legacy memory terms once (#26).
- Bengali and mixed-language task requests use the existing classification and workflow routing (#27).

The [local capability handoff evaluation](SORA_BACKEND.md#offline-handoff-evaluation)
checks reference provenance and publication-time freshness without a model.

[Owner Memory](PHASE4_MEMORY.md#owner-interface) documents structured goals,
preferences, metadata-only revision history, and private hypotheses.

The [custom UI guide](../web/README.md#review-tools-in-workspaces) locates
private project reviews, artifact previews and approved MCP reads. Chat is the
first workspace after sign-in, with collapsible navigation and history.
Conversation actions hold Memory and chat help. The Models view previews local
recommendations, and Knowledge Base shows pack eligibility.

## Workflow

Follow the [canonical engineering instructions](../AGENTS.md) for worktrees,
verification, owner approval and publication.

## Local runtime acceptance

- Verify immediate composer focus after sign-in with the authenticated browser gate.

The PR #80 merge candidate passed the authenticated browser workflow in an
isolated loopback environment after correcting a Models refresh that could
overwrite a pending provider selection. The acceptance check exercises chat
cancellation, synthetic image review, private planning, scripted read-only MCP,
provider recommendations, knowledge pack lifecycle, and defensive evidence
review and export. Headless Chrome correctly disabled native English and
Bengali voice controls without local speech support. Installed device voice,
live provider and MCP interoperability, and VPS acceptance remain owner checks.

## Pending

- AEGIS III follows merged #119. Verify the exact merged artifact before any
  separately approved #115 upgrade; owner login and private data checks are
  distinct from the synthetic historical migration rehearsal. The follow-up
  keeps valid Research sections despite independent malformed slots and
  prefers complete source lines within existing retrieval bounds.

- AEGIS II follows merged #118. The Knowledge Base now records absolute code
  lines for newly approved source; older rows and ambiguous excerpts keep
  chunk references. Score supplied synthetic answers locally using the
  existing five-case rubric. Do not treat that path as a live model check.
  Keep live Gemini blocked until exact input accounting and consent exist.

- AEGIS follow-up on merged #117: offline serialized budget regression and
  literal source-code citations. Gemini live evaluation remains blocked until
  this exact endpoint has documented compatible local token accounting and
  Saad separately approves execution. See [evaluation](SORA_AGENT_EVALUATION.md#optional-owner-run-live-evaluation).

- APEX applicability follow-up builds on merged #116. Keep stored edition
  identity and literal applicability in retrieval and final citations.
  APEX IV warns when conflicting local values combine a stated scope with
  an unknown scope; it keeps the quoted notices and cited values. Run the
  named applicability regression and bind browser acceptance to the final
  archive. Publication, CI and owner installation are separate gates.

- APEX evidence precision candidate: recheck signed numeric citations, local
  numeric conflicts and report integrity omissions. The owner must approve
  publication; no change to the running release, providers, or startup.

- [OMEGA #113](https://github.com/ztrace054-x/My_Agent/pull/113) and its
  [corrective PR #114](https://github.com/ztrace054-x/My_Agent/pull/114) are
  merged. #114 covers signed ranges, repeated statements, bounded excerpts
  and connector previews. Use the [revision-bound release evidence](SORA_RELEASE_ACCEPTANCE.md#verified-main-baseline-pr-114).
  See [Connectors](NEXUS.md) for setup. Keep the
  [eleven staged notes](knowledge-review/README.md) outside the active index.
  Any owner-approved installation or rollback still needs a verified backup
  and fresh runtime checks.

- [Public GitHub reads](SORA_PUBLIC_INTELLIGENCE.md#github-read-permissions)
  on #107. File checks passed against published source and documentation.
  The anonymous metadata request encountered an upstream rate limit.
  Keep both source IDs disabled unless the owner configures them.

- [NEXUS read-only interoperability](SORA_MCP.md#repeating-the-interoperability-check)
  on #106. The local SDK check is separate from external destination approval
  and live interoperability. Keep owner configuration unchanged.

- [Connector catalog and private search](NEXUS.md) on #105. Recheck the release browser gate before publication. Owner installation and live interoperability need separate approval.

- [Local project recall](PHASE4_MEMORY.md#local-project-recall) on #104.
  Run the six fresh-chat prompts in the authenticated browser gate.
  Owner-session retesting requires a separately approved update.

- [Multiline memory follow-up](PHASE4_MEMORY.md#multiline-project-requests)
  on #103. Run the authenticated release gate with scripted providers.
  Owner-device acceptance remains pending a separately approved update.
- Adaptive memory merged in #103. See [local examples and measurements](PHASE4_MEMORY.md#natural-requests-and-project-profiles).
  Recheck [independent cases](PHASE4_MEMORY.md#independent-review-on-the-102-branch)
  and the authenticated browser gate on each new candidate. Confirm CI
  and the approved archive before any separately authorized update.
- P0 runtime candidate on the #101 baseline. See [chat input and planning](SORA_BACKEND.md#chat-message-integrity)
  and [stream diagnosis](GEMINI.md#diagnosing-an-incomplete-stream). The
  [release browser gate](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
  checks draft overflow, interrupted replay and U+FEFF before `/kb` in all
  three chat modes. Verify CI on the submitted head after owner approval.
  The original prompts, installed model selection and
  live terminal sequence remain unverified. No rollout or provider spend.

- Knowledge Base workflow hints in the web UI ([PR #16](https://github.com/ztrace054-x/My_Agent/pull/16)); document management is already available.
- Owner-device acceptance of [local chat voice](../web/README.md#voice-in-ai-chat) with installed English and Bengali language support.
- Live Gemini quality, latency, and quota checks.
- VPS drills for monitoring, backup/restore, and rollback. See [owner-run production acceptance](SORA_PRODUCTION_ACCEPTANCE.md#owner-run-acceptance-for-the-reviewed-candidate).
- Broader multilingual QA with representative Bengali and English prompts and documents.

TITAN V's continuity replacement keeps one eligible, already scoped and
redacted prior owner message (at most 1,200 serialized bytes) on
self-contained coding and debugging turns if its long answer would not fit.
Answer-dependent references still require the answer, and the total prompt
budget is unchanged. Run `tests/test_continuity_replacement.py` to reproduce
the scripted dispatch scenarios. This candidate is not the original,
unrecovered TITAN III commit. Review and publication are separate gates.

TITAN IV adds a narrowly bounded [explicit companion definition](PHASE5_KNOWLEDGE.md#explicit-companion-definitions) lookup for compact `/kb`. Its review follows the merged continuity replacement; use the combined offline and exact-archive checks before publication.

NOVA I's isolated research candidate retains the complete, indented mapped-code
quote instruction, but removes redundant synthesis wording. Under the same
synthetic dense research budget, the packed evidence restored the #120 reference
order (28 to 29 records with frozen fixture identities), without additional
dispatches or changes to validation, consent, or configured budgets. Do not
infer live answer quality from the scripted fixture. Gemini live evaluation
remains fail-closed: the compatibility endpoint has no verified conservative
offline accounting method for the supported request, and a wire alias alone
does not identify the serving model. Confirm serving identity and accounting
before proposing a separately authorized live pilot.

NOVA II is a local review candidate on NOVA I. Verify the source-link,
memory relevance and Gemini accounting tests with the full offline release
gates. Long natural-language queries can veto Memory selection when the
tail names another known project. The first 64 tokens remain the bounded
phrase selection window. A project inventory over 64 fails closed for
this tail check. Explicit scope still takes precedence. No schema change.
No permission for live evaluation, publication, merge or installation.

NOVA III narrows static grammar, recognizes Bengali project scope conflicts,
recovers a bounded immediate owner correction after oversized history, and
supports optional owner-approved source IDs on uploaded code. Metadata is
additive and never grants sharing. Keep NOVA II as an exact comparison and
rollback rehearsal input. No live Gemini calls are authorized or validated.

NOVA IV verifies the integrated release directly against TITAN. Evidence
validation now rejects clipped plain scalar facts when currently supplied local sources
disagree on a recognized subject and unit, so a quote cannot evade conflict
detection by dropping its subject. Nonconflicting scalar quotes still work.
Preserve the original failed multi-section research holdout and full-quote
controls. This is extraction validation, not live-provider evaluation.

### ORBIT offline verification
Run `python -m pytest -q tests/test_orbit_provider.py tests/test_orbit_routes.py tests/test_orbit_workflows.py tests/test_orbit_cost.py`
in a synthetic state and secret-free process. The practical corpus tests
admission, model envelope, cited output and storage; its answer references are
not a live model-quality score. Deployment, owner installation, live usage and
managed startup changes remain separate gates.

### ORBIT II (local candidate)
[Local arithmetic and isolated OpenAI protocol testing](SORA_CALCULATOR.md)
reuse authenticated chat, paid request reservations and exact-model consent.
The calculator does not add general tool authority. Run the `test_orbit_ii_*`
contracts and exact archived Chromium gate with no real credentials.

### ORBIT III (local candidate)
[Supplied report processing and source provenance](SORA_SUPPLIED_REPORTS.md) stays local and preserves owner approval.

### NEXUS I offline review

See [the explicit OpenAI endpoint, local tool, and activation guide](SORA_NEXUS_OPENAI.md).
No live provider acceptance, publication, or owner installation follows from synthetic fixtures.

### NEXUS II private review
See [local tasks and OpenAI controls](SORA_NEXUS_OPENAI.md). Pending work
includes an authenticated multi-step task UI, live entitlement verification
by the owner and exact hosted CI. Do not activate paid endpoints or publish
on the strength of offline fixtures.

H29 closure: a verified numeric answer remains available as `partial` when
the confirmation request is denied by the local request or spend budget.
The original budget reason remains visible in SSE and saved state. Failed
initial admission, cancellation, and rejected confirmation remain distinct.
Interrupted operations never resume automatically. Material writes remain unsupported.

### CORTEX private review

See the [bounded local plan compiler](SORA_NEXUS_OPENAI.md#cortex-private-plan-compiler).
Run `tests/test_cortex.py` with offline fixtures. The compiler is for trusted
Python callers. The original HTTP preview takes explicit steps. See APEX I for the additional input shape. Earlier repetitive
prose can shrink on coding and debugging turns. Verify exact hosted CI before
release and keep provider activation and deployment pending owner approval.

### APEX I private candidate

See [snapshot request examples and offline preflight](SORA_NEXUS_OPENAI.md#apex-i-local-requests).
Run the offline APEX tests along with SENTINEL and NEXUS. The authenticated
task API still needs a dedicated UI. Preserve the intermittent history-poll
incident as unresolved. Neither a synthetic contention test nor a successful
browser pass identifies its original cause. Exact hosted checks, live provider
acceptance and owner release approval remain pending.

### VANGUARD review
An explicit "compare two documents" request now rejects extra supplied
snapshots before preview or authorization. Unnumbered comparison remains
bounded to two through seven documents. Disk-backed SQLite writer contention
can still fail closed before provider dispatch; preserve the original
history-poll incident separately and do not auto-retry paid reservations.
