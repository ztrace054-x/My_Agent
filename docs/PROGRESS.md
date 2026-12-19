# SORA progress log

Append one entry per merged PR; newest last. Status lives here and in [HANDOFF.md → Pending](HANDOFF.md#pending), outside agent instructions. Dates are GitHub merge dates in UTC. A merge confirms code landed, not a production rollout.

## Project instructions

- Consolidate project policy in [AGENTS.md](../AGENTS.md) and keep client entry points short.

## Release history

1. 2026-11-30 · PRs #1–#13 · Phases 1–21 (grouped) — See [the phase list](HANDOFF.md#sora-phases) for the phase and acceptance history. · `app/`, `web/`, `deploy/`, `docs/` · start with the handoff · historical baseline; stacked work landed together via #14.
2. 2026-12-01 · [PR #14](https://github.com/ztrace054-x/My_Agent/pull/14) · Feat/sora phase19 skills execution — Synced the stacked Phase 11–21 work into `main`, including backup/restore, deployment operations, retrieval, approved skills, reasoning and acceptance. · `app/conversation/`, `deploy/sora/`, `tests/` · run `python -m pytest -q tests/test_final_acceptance.py` · merged to `main`.
3. 2026-12-01 · [PR #22](https://github.com/ztrace054-x/My_Agent/pull/22) · Document the SORA SQLite data model — Documented the SQLite tables, ownership boundaries, and backup/migration checks. · `docs/DATA_MODEL.md` · use the schema and restore checklist · merged to `main`.
4. 2026-12-01 · [PR #21](https://github.com/ztrace054-x/My_Agent/pull/21) · Ignore local backups and rotated logs — Added ignore rules for untracked local backups and rotated logs. · `.gitignore` · check a matching path with `git check-ignore <path>` · merged to `main`.
5. 2026-12-01 · [PR #20](https://github.com/ztrace054-x/My_Agent/pull/20) · Add a standalone Gemini smoke check — Added a standalone Gemini smoke check. · `scripts/gemini_smoke.py` · owner runs `python3 scripts/gemini_smoke.py` with private provider configuration · merged to `main`.
6. 2026-12-01 · [PR #19](https://github.com/ztrace054-x/My_Agent/pull/19) · Wait for private proxy socket permissions in deployment test — Fixed a deployment test race by waiting for private proxy socket permissions before probing. · `tests/test_vps_deployment.py` · check the VPS deployment tests in backend CI · merged to `main`.
7. 2026-12-01 · [PR #17](https://github.com/ztrace054-x/My_Agent/pull/17) · Add owner Knowledge management to the web UI — Added authenticated Knowledge Base upload, search, and document management in the web app. · `web/src/app.ts`, `app/conversation/server.py`, `app/conversation/knowledge.py` · open **Knowledge Base** and search an approved sample · merged to `main`.
8. 2026-12-01 · [PR #15](https://github.com/ztrace054-x/My_Agent/pull/15) · Default the server provider to Gemini — Made Gemini the default server provider when no provider is selected in server configuration. · `app/conversation/providers.py`, `docs/GEMINI.md` · compare the authenticated provider status with the Gemini setup guide · merged to `main`.
9. 2026-12-02 · [PR #23](https://github.com/ztrace054-x/My_Agent/pull/23) · Document the SORA session handoff — Added a handoff covering startup, provider setup, phases, and the PR workflow. · `docs/HANDOFF.md` · follow **Run locally** in the handoff · merged to `main`.
10. 2026-12-03 · [PR #24](https://github.com/ztrace054-x/My_Agent/pull/24) · Add bounded deep research mode to SORA — Added bounded, cancellable research over approved Knowledge Base excerpts, with progress, citations, and quota handling. · `app/conversation/deep_research.py`, `engine.py`, `docs/SORA_DEEP_RESEARCH.md` · send `/research <question>` with an approved shared document · merged to `main`.
11. 2026-12-03 · [PR #25](https://github.com/ztrace054-x/My_Agent/pull/25) · Add Deep research to the SORA chat composer — Added a Deep research composer toggle that sends `/research` and reuses chat progress and cancellation. · `web/src/app.ts`, `web/dist/app.js` · turn on **Deep research** in the composer and send a question · merged to `main`.
12. 2026-12-03 · [PR #26](https://github.com/ztrace054-x/My_Agent/pull/26) · Preserve Bengali words in memory and retrieval — Preserved Bengali combining marks during search and rebuilt legacy owner-memory terms once without changing memory or audit rows. · `app/conversation/tokenizer.py`, `memory.py`, `backup.py` · search for a complete Bengali word and test migration on a backup copy · merged to `main`.
13. 2026-12-03 · [PR #27](https://github.com/ztrace054-x/My_Agent/pull/27) · Recognize Bengali task and workflow keywords — Added mark-aware Bengali and mixed-language keywords to task and workflow classification. · `app/conversation/context.py`, `reasoning.py`, `task_language.py` · run `tests/test_reasoning.py` and `tests/test_context_selection.py` · merged to `main`.
14. 2026-12-03 · [PR #28](https://github.com/ztrace054-x/My_Agent/pull/28) · Refresh the SORA handoff after Phase 21 — Updated the handoff with merged features, remaining work, English as the default reply language, and the private owner-run Gemini check. · `docs/HANDOFF.md` · review **After Phase 21** and **Pending** · merged to `main`.
15. 2026-12-03 · [PR #29](https://github.com/ztrace054-x/My_Agent/pull/29) · Document SORA’s authorized bug bounty workflow — Added an advisory bug bounty workflow and a fill-in written scope record; no automated testing or target access. · `docs/BUG_BOUNTY_WORKFLOW.md`, `docs/templates/program-scope-record.md`, `docs/HANDOFF.md` · open the workflow and review its scope and redaction checklist · merged to `main`.

16. 2026-12-03 · [PR #18](https://github.com/ztrace054-x/My_Agent/pull/18) · Add provider and model switching to the chat header · The owner can select a configured provider and model during a session. The selection resets on server restart. · merged to `main`.

17. Open for review · Consolidate Codex CLI repository instructions in [CODEX.md](../CODEX.md) and make AGENTS.md its entry point.

18. [PR #34](https://github.com/ztrace054-x/My_Agent/pull/34) · Open for review · Add separate Penetration Testing and Bug Bounty backend workspaces with project context, written scope and Rules of Engagement, planning, findings, text evidence, and history. See [Security workspaces](SORA_SECURITY_WORKSPACES.md).

19. Open for review · Integrate the custom dark workspace UI with live owner auth, chat, model selection, cited research, Knowledge Base, and security workspace records. See the [frontend guide](../web/README.md).

20. Open for review · Add grounded defensive advisory skills, typed local tool contracts, and bounded citation-checked output with audit events. See [Skill execution](SORA_SKILL_EXECUTION.md).

21. Open for review · Add cached public vulnerability intelligence from NVD, MITRE CWE, CISA KEV, GitHub, and OSV to grounded defensive skills. See [Public vulnerability intelligence](SORA_VULNERABILITY_INTELLIGENCE.md).

22. Open for review · Add ephemeral working context, owner-approved feedback, ranked local retrieval, and byte-bounded workspace evidence with provenance. See [Owner memory](PHASE4_MEMORY.md).

23. Open for review · Add bounded domain prompt profiles, scoped follow-up skill selection, and synthetic decision and evidence evaluations. See [SORA backend](SORA_BACKEND.md).

## CI updates

- The existing regression workflow runs on pushes to `main` and includes a frontend job that rebuilds `web/dist/`, checks the committed assets, and tests the rebuilt bundle.

## Known limits

- [PR #33](https://github.com/ztrace054-x/My_Agent/pull/33) · Search and retrieve bounded article introductions through the free MediaWiki API, with the existing cancellation, prompt budget, and quote checks. See [Deep research](SORA_DEEP_RESEARCH.md).
- [Deep research](SORA_DEEP_RESEARCH.md) uses shared Knowledge Base excerpts and can optionally search English Wikipedia. Defaults: 3 retrieval steps, at most 2 model calls, 1,536 requested output tokens, 24,000 prompt bytes, and a 45-second cap or the shorter provider timeout. Quota stops the run; there are no automatic retries.
- Live Gemini quality, latency, and quota checks remain pending.

## Not built yet

- Automated duplicate-finding checks and finding lifecycle transitions remain pending.
- Knowledge Base workflow hints are still open in [PR #16](https://github.com/ztrace054-x/My_Agent/pull/16); the document-management UI is already on `main`.
- Voice is pending. VPS monitoring, backup/restore, and rollback drills remain pending; production validation is not implied by the provisioning code.

- Added local workspace evidence reports, source and digest checks, bounded same-target correlation,
  snapshot-bound owner decisions, CVSS interpretation and optional background references in Analysis.

- Added owner-approved, workspace-scoped plans for local evidence review and remediation
  research, with bounded steps, cancellation and evidence-grounded synthesis.

- Open for review · Add the [agent intelligence evaluation baseline](SORA_AGENT_EVALUATION.md) with offline routing, memory, grounded output and planner checks, cost metrics, and a separate owner-run live rubric.

- Open for review · Add [held-out retrieval relevance checks](SORA_AGENT_EVALUATION.md#held-out-retrieval-relevance) and a bounded term-proximity tiebreaker for complete literal matches.

- Open for review · Add [adaptive /kb context and sufficiency checks](SORA_AGENT_EVALUATION.md#adaptive-kb-context-and-evidence-sufficiency) with an independently labeled multilingual offline benchmark.

- Open for review · Improve [persistent memory context relevance](SORA_AGENT_EVALUATION.md#persistent-memory-context-relevance) by filtering redundant single-term matches, with multilingual offline checks for provenance, freshness and isolation.

- Open for review · Improve [chat intent and skill routing](SORA_AGENT_EVALUATION.md#deterministic-intent-and-chat-skill-routing) with local clarification, isolated editing routes and Bengali advisory cues; tool authorization is unchanged.

- Open for review · Improve [public advisory cache quality](SORA_VULNERABILITY_INTELLIGENCE.md#offline-cache-evaluation) with version-aware selection, anti-rollback handling and incremental refresh writes.

- Open for review · Improve [terminal write recovery](SORA_OPERATIONS.md#offline-fault-injection-results) with fair local reconciliation, durable outcome preservation, and an offline fault-injection benchmark.

- Open for review · Import owner-supplied security artifacts as redacted, deduplicated workspace findings and evidence with import provenance. See [Import security artifacts](SORA_SECURITY_WORKSPACES.md#import-security-artifacts).

- Open for review · Add local, version-aware finding triage with cross-tool evidence links, false-positive review signals, priority rationale, and source-listed remediation candidates. See [Finding triage](SORA_SECURITY_WORKSPACES.md#finding-triage).

- Open for review · Persist bounded agent plans and checkpoints in SQLite, fence interrupted execution, and expose explicit recovery and progress controls in finding Analysis. See [Local agent plans](SORA_BACKEND.md#local-agent-plans).

- Open for review · Add owner-approved bounded automation for local task reads with pause, uncertainty checkpoints and synthesis provenance. See [Local agent plans](SORA_BACKEND.md#local-agent-plans).

- Open for review · Add a consent-gated owner-run evaluation for live providers and knowledge connectors, grounded retrieval, Deep Research and approved local workflows. See [Optional owner-run live evaluation](SORA_AGENT_EVALUATION.md#optional-owner-run-live-evaluation).
- Open for review · Restore the release allowlist's canonical order and include the current runtime imports; run the release gate for relevant main changes. Check the same HTTPS origin in service preflight and at startup, require expected startup probe statuses, and document [owner-run production acceptance](SORA_PRODUCTION_ACCEPTANCE.md#owner-run-acceptance-for-the-reviewed-candidate).
- Open for review · Add eight [specialized defensive reviews](SORA_SKILL_EXECUTION.md#specialized-defensive-reviews) using the bounded shared-evidence route, with English/Bengali cues and no executable authority.

### Controlled local artifact inspection

Added checksum-bound plans for Python source, dependency manifests, JSON settings,
sanitized HAR and structured security logs. The local worker emits typed counters
with checksum provenance. Conversation-granted operations can explicitly use
those summaries in the matching grounded skill alongside shared Knowledge Base
and cached advisory evidence. See [SORA skill execution](SORA_SKILL_EXECUTION.md).

- Open for review · Add seven owner-approved [cybersecurity knowledge packs](SORA_KNOWLEDGE_PACKS.md) with source, rights, review dates, and bounded shared retrieval.

- Open for review · Add a [read-only defensive assessment summary](SORA_SECURITY_WORKSPACES.md#defensive-assessment-guidance) for authorized target records, evidence gaps, review status, and optional local background.

- Open for review · Add [local professional report exports](SORA_SECURITY_WORKSPACES.md#local-report-exports) with evidence-linked templates, bounded remediation guidance, and explicit snapshot approval.

- Open for review · Add [private assessment lessons](SORA_SECURITY_WORKSPACES.md#owner-approved-assessment-lessons) with verified-source provenance, correction history, rollback and separately bounded skill-aware retrieval.


- Open for review · Integrate installed skills, locally granted inspections,
  reviewed knowledge packs, scoped assessment guidance, report downloads, and
  private lesson revisions into the existing SORA views. Use authenticated
  catalog routes and the existing grant, snapshot, and workspace APIs.

- Open for review · Add [local provider recommendations and model budgets](SORA_PROVIDER_ROUTING.md).
  Preserve manual selection and require destination-bound cloud context approval.

- PR #63 CI follow-up · Exercise report redaction through the real provider router
  with and without a model profile; keep provider transport scripted and offline.

- PR #63 CI follow-up · Synchronize the management test before its fixture writes
  output, so its active-turn and authorization checks do not race a SQLite commit.
  The existing lock-timeout test and production transaction behavior are unchanged.

- Open for review · Reuse the request-local synthesis byte count to reduce
  [offline research resource consumption](SORA_DEEP_RESEARCH.md#offline-resource-profile)
  without changing selected evidence, prompt bytes or model-call counts.

- Open for review · Enforce bundled knowledge freshness at retrieval, avoid
  chunk reindexing for unchanged pack bytes, preserve changed-content citation
  identity, and support snapshot-approved owner-local retirement.

- Open for review · Connect scoped assessment guidance to current local task
  checkpoints and existing finding, report, and lesson actions. Reject stale
  checkpoints on both manual and workflow reference retrieval.

- Open for review · Record the [PR #66 practical evaluation](SORA_AGENT_EVALUATION.md#practical-evaluation-after-pr-66).
  Add bounded multilingual incident and Memory checks to the existing live harness,
  and count unsupported citations before validation. The offline checks passed.
  The live Gemini run remains with the owner.

- Open for review · Keep local service readiness independent of model
  configuration, warn separately on unavailable inference, and show approved
  inspection results when model-assisted review cannot start.

- Open for review · Resolve short English/Bengali follow-ups only against
  eligible recent context. Fence explicit topic changes, redact reused history,
  and keep missing or over-budget references local. The offline check improved
  from 3/22 to 22/22 without new provider calls or approval changes.

- Open for review · Add a disabled-by-default OpenAI text-streaming adapter
  with exact destination consent, bounded model profiles, and offline wire
  verification. Preserve manual selection, Gemini, Groq, and local workflows.

- Open for review · Preserve exact background reference provenance across
  local planner capabilities and reject stale evidence or references at
  publication. The independent offline handoff check improved from 1/8 to 8/8.

- Open for review · Add typed goal and preference recall, keep reviewed
  hypotheses private, preserve expiration across corrections, and expose
  metadata-only revision history in the owner-local Memory CLI.

- Open for review · Check managed restore capacity before copying private
  databases. Include restore storage in local monitoring and preserve known
  disk alerts when one volume cannot be sampled.

- Open for review · Preview owner-uploaded documents and security reports
  locally. Add opt-in screenshot review with metadata stripping, exact
  destination consent and unverified results kept out of stored evidence.

- Open for review · Add [local chat voice](../web/README.md#voice-in-ai-chat)
  with held dictation, editable drafts, English and Bengali capability checks,
  and cancellable playback through device voices. Keep sending and streaming
  on the existing authenticated chat path.

- Open for review · Add opt-in, workspace-bound MCP discovery and resource reads
  with exact destination approval, bounded transport, and redacted owner-only
  output. MCP cannot install servers, run tools, or populate model context.

- Open for review · Add private project reviews using existing Memory and
  read-only assessment task state. Keep deadlines, progress and next-action
  advice local; require owner confirmation for all retained changes.

- Open for review · Add bounded English, Bengali, and Spanish response-style
  revisions over eligible ordinary replies, with no new provider calls or
  Memory writes. See [offline results](SORA_BACKEND.md#offline-response-style-check).

- Open for review · Keep traceable same-target inventory links from triage
  in both report templates, and disclose candidates omitted for missing
  exportable provenance. See [local report exports](SORA_SECURITY_WORKSPACES.md#local-report-exports).

- Open for review · Integrate supported capabilities from PRs #63–79 into
  [the existing workspace UI](../web/README.md#review-tools-in-workspaces).
  Add separate approvals for PNG transmission and MCP resource actions,
  show private planning and pack lifecycle, and link remediation evidence
  back to its source finding. The provider status tests cover the explicit
  vision flag for unconfigured and vision-enabled selections.

- 2026-12-09 · Keep a pending provider selection when Models refreshes and
  ignore status responses superseded by a provider switch. Reproduced the
  overwrite in the verified PR #80 candidate and added a delayed-refresh
  regression to the isolated browser acceptance workflow.

- Open for review · Consolidate the [post-#81 release evidence and owner
  handoff](SORA_RELEASE_ACCEPTANCE.md). Live providers, native voice,
  MCP interoperability and VPS acceptance remain owner checks.

- Open for review · Clarify chat capability limits, keep workflow metadata
  private, add bounded technical guidance, and distinguish known provider
  failure signals. See [offline conversation checks](SORA_BACKEND.md#conversation-quality-and-capability-boundaries).

- 2026-12-10 · Ground capability, RAG privacy, and authorization explanations
  across direct and short follow-up turns. English remains the response
  default; non-English inputs still select relevant notes. Focused offline
  contracts cover prompt delivery; model compliance remains owner-run.

- Open for review · Explain the local approval and model-sharing steps when
  asked to remember something across chats. Distinguish an empty recall
  result from a disabled capability. Offline checks cover prompt delivery
  and confirm that chat writes, share consent, and scope enforcement are
  unaffected. See [owner memory](PHASE4_MEMORY.md#owner-interface).

- Open for review · Add loopback owner review and revision of conversational
  memory drafts in the chat UI. Reuse existing scope, duplication, expiry,
  audit and model-sharing rules. See [owner memory](PHASE4_MEMORY.md#owner-interface).

- Open for review · Add opt-in private conversational capture and local
  recall, with scoped project-name matching, guarded corrections and
  expiry. Keep consent, Memory review, and verified workspace lesson
  boundaries in [owner memory](PHASE4_MEMORY.md#local-conversational-memory).

- Open for review · Route standalone saved-preference questions in loopback
  chat to existing local Memory inventory. The authenticated two-chat
  fixture verifies automatic capture and zero model dispatch for recall.

- Open for review · Preserve the visible answer when a delayed older-page
  response overlaps SSE or the authoritative chat refresh fails. The
  authenticated browser checks that Enter, Send, and local recall retain
  the selected conversation without creating an extra chat.

- Open for review · Show local recall questions and answers in the active chat
  view. Personal inventory handles “What do you remember about me?” locally.
  Recall remains ephemeral, with no saved chat turn or provider context.

- Local verification · Add a [release-bound offline browser gate](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
  for the verified extraction and Chromium-served assets. The authenticated
  synthetic fixture checks mismatch rejection, chat recovery, private
  capture and recall, and provider consent.

- Open for review · Keep advisory applicability indeterminate when a finding
  cites an advisory without a current comparable range and the other
  comparisons only exclude the observed version. Triage and draft reports
  preserve individual comparisons. Synthetic cases cover missing, stale,
  incomparable, fully comparable, and alias-linked advisories.

- Local candidate · Redesign the authenticated workspace around Chat, with a
  liquid-glass welcome orb, responsive navigation, collapsible history, a
  contextual composer, and safe Markdown for completed replies. Rebuild the
  shipped assets and extend offline browser coverage for the new entry point,
  responsive controls, and untrusted reply rendering. The welcome view and
  composer fit the browser viewport, with independent transcript scrolling.

- Set initial workspace focus during entry so the next frame cannot
  redirect Enter away from the composer. Check web/qa/conversation.mjs.

- Open for review · Add [four public metadata lookups](SORA_PUBLIC_INTELLIGENCE.md)
  to the owner API. Crossref DOI, npm latest, Open-Meteo current weather and
  Frankfurter conversion use source-specific opt-in and approval. Offline
  fixtures cover fixed request targets, validation, cooldowns, upstream
  failures, and zero inference or chat writes. Gemini and Groq remain on
  existing adapters. OpenRouter and reputation feeds are deferred.

- Open for review · Route direct English DOI, npm, current-weather and FX
  requests through inline approval in the M4 chat. The approved values are
  session-bound and single-use. Results show source attribution and stay
  outside saved history and model context. See [the chat workflow](SORA_PUBLIC_INTELLIGENCE.md#chat-workflow).

- Open for review · Keep standalone public lookups on the exact-input preview
  path in Reasoning mode. Explicit commands and Research mode retain their
  existing precedence. Cover the routing in the release browser fixture.

- Open for review · Answer scoped project progress, completion, decision and
  next-action questions from private local records in Chat. Distinguish
  recorded workflow completion from evidence still verified under the current
  scope. Keep these reads ephemeral and outside provider context.

- Open for review · Reject stale local task checkpoints on explicit resume
  before marking them ready or spending an additional attempt. Existing
  execution-time checks and owner approvals remain in force.

- E4: [Deep Research evidence integrity](SORA_DEEP_RESEARCH.md#e4-evidence-integrity)
  retains distinct same-chunk windows within the existing budget, without
  displacing original sources, and flags omitted numeric disagreements.
  The labeled offline corpus rose from 8/12 to 12/12 correct; M1 retrieval
  and the approved UI are unchanged. Exact-archive browser acceptance remains pending.

- E5: [advisory remediation cross-check](SORA_SECURITY_WORKSPACES.md#e5-cross-check-a-remediation-candidate-against-cited-advisories)
  withholds source-listed versions affected by, or indeterminate under,
  another cited active advisory for the same component. Offline evidence
  outcomes improved from 10/13 to 13/13 with no new permissions, UI changes
  or model calls. E4/E5 browser acceptance is tracked separately.

- E6: [final revision-bound benchmark](SORA_EVOLUTION_E6.md) consolidates
  prior evidence and adds three held-out private-progress/public-lookup
  owner journeys. No production changes. Exact package offline checks
  passed; owner-installed, browser and live acceptance remain separate.

- P0 runtime reliability · Reproduced pre-submit browser clipping, a
  procedural plan selecting a grounded skill, and an interrupted partial
  reply on scripted EOF against #101. Preserve the draft and validate the
  4,000-code-point limit, isolate recognized planning requests, and parse
  complete Chat Completions events with strict terminal checks. Review
  found a pasted U+FEFF could route `/kb` to ordinary chat. Align command
  boundaries, preserve original input and keep explicit commands ahead of
  mode prefixes. Added
  [offline regressions](SORA_BACKEND.md#chat-message-integrity) and
  [owner diagnostic guidance](GEMINI.md#diagnosing-an-incomplete-stream).
  The cause of the original provider interruption remains unknown.

- Adaptive memory · Route bounded English, Bengali and mixed remember
  requests locally. Store related project details in a private revision,
  respect retention vetoes and require review for expired matches. See
  [evaluation and future corpus proposal](PHASE4_MEMORY.md#offline-comparison-against-102).
  Independent review added Bengali spelling variants, indirect refusals,
  ambiguous fields, transaction rollback and expiry at write time.
  Run `tests/test_adaptive_memory.py` and the authenticated release gate.

- [Multiline project memory](PHASE4_MEMORY.md#multiline-project-requests)
  accepts labeled English profiles with bounded verification requests.
  Check committed content before acknowledging a save, keep unsent drafts
  scoped to their chats and exercise disconnected Enter and Send in Chrome.

- [Local project recall](PHASE4_MEMORY.md#local-project-recall) · Route
  English project questions locally, prioritize the profile in summaries
  and show verified memory outcomes in chat. Exercise the ATLAS prompts
  in the release browser gate and run test_memory_profiles.py.

- [NEXUS](NEXUS.md) · Added authenticated connector discovery, private cited
  search, tab-local outcomes and connection failure guidance. Compare the
  scripted routing cases and run the release and development browser gates.

- [Read-only MCP interoperability](SORA_MCP.md) · Checked FastMCP JSON and
  SSE over local TLS. Bound previews to the approved URI, cleared stale
  outcomes and added cancellation, timeout and recovery coverage.

- [Backup and restore](SORA_BACKUP_RESTORE.md) · Proposed fix: reject oversized manifests before validating or restoring a backup. The synthetic regression covers the 16 KiB boundary and checks that a rejected restore publishes nothing.

- [GitHub metadata and pinned files](SORA_PUBLIC_INTELLIGENCE.md#github-read-permissions)
  use the public lookup preview, explicit approval, shared host backoff,
  literal output and no model context. Added browser cancellation for
  approved public lookups and checks for invalid or mismatched results.

- OMEGA candidate · Joined the 16-note pilot and 44 additional references with
  selective synchronization, local comparisons, source and report previews,
  package checks and owner-reviewed lesson reuse. Added regression coverage for
  stale citations, routing and unchanged lesson drafts. Follow-up checks
  covered edition selection, quoted ranges and English/Bengali status routing.
  Test-only fixes synchronize the research worker and assert oversized
  requests at the headers. See [NEXUS](NEXUS.md#engineering-workflows).

- Delivery correction after #113 · Protected signed ranges, grouped attributed
  repetitions in comparisons and recovered late evidence under tight budgets.
  Added public lookup forms and server setup guidance to the existing
  [Connectors dialog](NEXUS.md). Clarified local single-file review.

- ASCEND candidate · Routed explicit public GitHub repository metadata wording
  to the existing fixed-host, owner-approved lookup. Added authenticated
  positive and negative routing regressions and an offline browser check for
  a disabled source. Updated the revision-bound release handoff for #114 and
  retained historical #81 evidence. No connector permission or shipped UI
  change. Verify CI at the submitted and merged revisions before release.

- APEX evidence precision candidate · Keep signs in cited numeric excerpts and
  flag unrepresented signed local conflicts. Exclude malformed stored evidence
  from exports without losing intact observations or accepting stale approval.

- APEX applicability follow-up · Retain separate versioned source identity,
  keep explicit applicability in bounded local evidence, and require exact
  same-citation conditions in local answers. Linked to merged #116's signed
  quotation and report-integrity guards. APEX IV adds an authenticated
  regression and a comparability warning for disagreeing scoped and
  unscoped values. No new execution authority.

- AEGIS evaluation trust · Block live Gemini before provider setup when exact
  input accounting is unverified. Test request, input and output ceilings on
  the final serialized offline fixture. Preserve literal Python/JS/TS evidence
  layout in cited local answers. No provider quota or capability changes.

- AEGIS II · Bind validated local source excerpts to original line ranges
  and document digests; preserve legacy fallback and code formatting.
  Score separately supplied answers against the existing frozen evaluation,
  with zero dispatch and a distinct planner/citation outcome.

- AEGIS III · Isolate malformed Research slots without losing independently
  verified sections. Preserve complete available source lines when coverage
  and byte limits permit. Fault-test historical provenance migration and
  verify both outcomes in the isolated Chromium release flow. Pin the UUID
  collision from #119 post-merge CI and check the actual citation range,
  rather than rejecting an unrelated digit sequence.

- TITAN I candidate · Require whole available mapped code lines in validated
  quotations so a clipped expression cannot be published as the implementation.
  Add a fixed, no-dispatch scorer for supplied delivery and interval diagnoses.
  Historical OMEGA, installed release, live providers, and permissions unchanged.

- TITAN II candidate · Track original source line boundaries from ingestion
  through bounded retrieval. Label partial and historically unknown edges
  without reindexing. Retain distinct cited documents and editions without
  implying their independence.

- TITAN V continuity replacement · Independently reproduce the short
  owner-message loss under a tight budget and retain that message on
  self-contained engineering turns when its oversized answer cannot fit.
  The original TITAN III Git object was not recovered. This is a new
  candidate, with separate fixture results and release gates.

- TITAN IV verification candidate · Keep accepted retrieval as the primary
  pass and append at most one explicitly named, shared declaration candidate
  if it fits. Never infer the source relationship. Preserve source identity
  and leave the release sequence gated on earlier TITAN work.

- NOVA II local candidate · Restrict direct source references to complete
  shared modules, guard late project conflicts, tighten the offline Gemini
  fixture gate and exercise a synthetic native ledger. Review remains pending.

### NEXUS I

- Added opt-in, endpoint-bound OpenAI Responses and corrected Luna Chat function parameters.
- Kept ordinary arithmetic local; bounded explicit calculator continuation and owner-approved CSV statistics.
- Added sanitized OpenAI throttle classification and additive request telemetry.
- Verification distinguishes mock protocol behavior from live provider behavior.

### APEX I private candidate

- Connected bounded bilingual requests to local task preview, approval and verified delivery.
- Preserved terminal outputs during authorized recovery and bound native confirmation data to the original receipt.
- Added offline paid-profile checks and lossless record serialization. Live activation remains pending.
