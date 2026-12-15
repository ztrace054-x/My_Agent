# Penetration Testing and Bug Bounty workspaces

Use a separate workspace for each engagement or program. Both types expose the
same owner-authenticated API. The workspace kind is fixed at creation. Project
IDs partition targets, authorization records, notes, plans, findings, evidence,
and history. Registered targets are labels for records and scope checks.
Workspace requests make no target connections.

## HTTP API

Requests use the existing owner session, origin rules, and JSON API headers.
Paths below start at `/api/v1/workspaces`. POST creates an immutable record
unless the endpoint is identified as a lookup. Created resources return 201 and
lookups return 200. Lists return up to 50 items.

| Method | Path suffix | Request and result |
| --- | --- | --- |
| GET | empty | List projects. Optional `?offset=0`. |
| POST | empty | Create from `kind` (`pentest` or `bug_bounty`) and `name`. |
| GET | `/{project}` | Project metadata. |
| GET | `/{project}/{kind}` | List records of that kind in sequence order. |
| POST | `/{project}/{kind}` | Append a record using the fields below. |
| GET | `/{project}/records/{id}` | Read one record in the project. |
| GET | `/{project}/history` | Append-only history with record ID, kind, parent, sequence and UTC timestamp. The project metadata supplies its creation timestamp. |
| POST | `/{project}/scope` | Look up `target` ID and `operation`. Returns `allowed`, `reason` and the applicable authorization ID when allowed. |
| POST | `/{project}/targets/{target}/report/{draft or finalize}` | [Local report exports](#local-report-exports), with explicit snapshot approval for finalization. |
| GET/POST | `/{project}/findings/{finding}/lessons` | Read correction history or append an explicitly approved [assessment lesson](#owner-approved-assessment-lessons). |
| POST | `/{project}/targets/{target}/assessment` | Read-only [defensive assessment guidance](#defensive-assessment-guidance). Body may be `{}`. |
| POST | `/{project}/context/resolve` | Look up a `query` with the explicit boolean `include_shared_knowledge`. Returns notes and project memory. Set `include_evidence` or `include_public_intelligence` to opt into those sections. |

Record lists and history accept `?after=<seq>`. Use the last returned sequence
to continue. Sequence values can have gaps. Records return `id`, `project`,
`kind`, `parent`, `seq`, `created`, and `data`. A missing or foreign-project ID
returns 404. Invalid inputs return 400, a duplicate target returns 409, and a
plan outside the current scope returns 403.

| Record kind | Required fields |
| --- | --- |
| `context` | `text` |
| `target` | `host`, one exact DNS name or IP address |
| `authorization` | `target` ID, `written_permission`, `rules_of_engagement`, UTC `expires` in YYYY-MM-DDTHH:MM:SSZ format, `operations` list, and `approve: true` |
| `revocation` | `target` ID, `reason` |
| `plan` | `target` ID, `title`, `notes` |
| `finding` | `target` ID, `title`, `description` |
| `evidence` | `finding` ID, `name`, `text`. Response includes a SHA-256 digest of the stored UTF-8 text. |

Text bodies are capped at 8,000 characters and the existing HTTP body limit
also applies. Evidence is owner-supplied text. Review and redact it before
storing it. Findings and evidence can record prior observations independently
of the current authorization. The owner can still read historical records
after revocation.

## Authorization and context

An authorization records the owner's explicit confirmation of the supplied
written permission and Rules of Engagement. The owner checks the source and
interprets its legal and operational terms. The backend evaluates the
structured fields deterministically. It uses the latest authorization or
revocation for the exact target in that project. The grant must be unexpired
and list the requested operation. Wildcards, CIDRs, URLs, and implicit scope
inheritance are excluded. Grant, revocation, and plan writes serialize on the
same database transaction layer. Plan creation rechecks scope at write time
and stores the authorization ID used for that decision.

The operation registry covers `assessment_plan` and `evidence_review` for
advisory workflows. A scope result describes the current record and can change
after it is returned. The internal Workspaces service provides plan creation,
read-only scope evaluation, and explicit context resolution as separate entry
points. It shares SORA's tool-policy decision interface.

Context resolution returns up to three recent project notes, up to three
matches from existing owner memory under the project UUID, and optional
excerpts from the existing shared Knowledge Base. Workspace UUID memory is
private and excluded from regular chat context. Treat every returned text
field as untrusted data when rendering or preparing a model prompt.
Context resolution runs locally without invoking a model.

Project data is stored in the conversation SQLite database and covered by the
paired backup. Existing databases acquire the workspace tables on startup.


The context resolver ranks recent notes and optional evidence by relevant
terms within the authenticated project. Compressed results carry original
record IDs and character offsets. Evidence also retains its finding ID and
original SHA-256 digest. Full records remain available through the record
endpoint. Optional public intelligence comes from exact-ID cache matches.
All sections have separate UTF-8 context caps. Context resolution stays local,
and the HTTP route cannot write owner memory or send project context to a
provider.

## Defensive assessment guidance

Use the owner-authenticated `POST /api/v1/workspaces/{project}/targets/{target}/assessment`
lookup for a summary of recorded work on one target. It requires the current
written authorization to allow both `assessment_plan` and `evidence_review`.
Revoked, expired, or partial grants are denied. No plan, task, approval,
observation, or owner decision is created, and nothing runs on a target.

- Send `{}` for the local summary only. The workspace type selects a written
  engagement review or a program-rules review. An optional `query` such as
  `API security review: page-size bounds` selects a defensive specialization
  through existing English/Bengali skill routing. Competing focus cues are
  flagged for clarification. This does not activate tool operations.
- The response associates the latest plan with its recorded authorization
  and summarizes up to 12 most recent registered findings in one read
  transaction. Per finding it checks up to 40 attached evidence records
  (41st detects truncation), deduplicates valid evidence, and reuses the
  snapshot checked by the existing finding-review flow. Changed evidence
  or a new grant invalidates old decisions. Only a current owner decision
  counts as reviewed. An integrity failure, missing evidence, inconclusive
  decision, or incomplete window is visible, not treated as verified.
- Each finding has a read-only `handoff` with an action cue and, when
  applicable, the most recent active task for that exact target and current
  grant. The assessment card displays the cue next to **Open finding**.
  It can point to attaching an existing artifact, reviewing a paused task,
  drafting a report, or optionally retaining a private process lesson.
  Task expiry is checked without writing, and neither checkpoint contents nor
  resume tokens are returned. Open the finding's existing task controls for
  any approved action. A conversation inspection grant remains separate.
- When evidence or the owner decision changes after inspection, the handoff
  points to cancelling the old task and creating a fresh plan if needed.
  Manual and workflow reference retrieval and synthesis recheck the full
  inspection checkpoint before use. Guidance can detect evidence/review drift
  but is not an approval and does not guarantee that a later step will pass.
  A fresh approval, current authorization, and existing budgets still apply.
- Up to five recommendations prioritize evidence integrity and coverage
  gaps, then planning or owner review. Priority is **review order**, not
  vulnerability severity. Snapshot IDs, finding IDs, and failed-evidence
  IDs let the owner inspect the original records. Counts describe the
  sampled records, not target coverage, control effectiveness, or a
  compliance score. An empty window does not mean the target is safe.
- Set `include_background: true` with a focused `query` to get separate,
  bounded excerpts from that project's Memory, shared Knowledge Base
  (including approved [knowledge packs](SORA_KNOWLEDGE_PACKS.md)), and the
  local public advisory cache. Exact identifiers are needed for advisory
  matches. Background never changes evidence status or authorizes work;
  Memory is project-wide context, not evidence about the selected target.
  These reads stay local. There are no model calls or network requests.

In **Workspaces**, open **Assessment guidance and reports**, select a
registered target, and choose **Load assessment guidance**. Background
references and private lessons have separate opt-in controls and require a focus.
Coverage describes the stored record window. Finding links open the existing
Analysis view. The lookup runs locally without a model or target connection.

## Owner-approved assessment lessons

Drafting from reviewed evidence prepares editable private guidance in the browser.
The owner supplies the cause, correction, check and scope. Preparing a draft
clears approval. Withdrawal requires its own reason, current snapshot, version
and approval. It appends an immediately expired revision without revising the
finding. Earlier guidance stays in history and cannot resume automatically.

In **Findings**, open **Analyze** and expand **Private assessment lessons**.
Review the revision history, then explicitly approve a new lesson, correction,
or restored wording against the current verified finding. Enter an expiry in
UTC. Use **Include matching private lessons for this target** in Workspaces
to review relevant lessons alongside assessment guidance.

Lessons record an owner's reusable **defensive process guidance**, not facts
about a system. The owner supplies the wording and reason. Nothing is learned
automatically from a model, report, upload, advisory, or free-form conversation.

Use `POST /{project}/findings/{finding}/lessons` with `approve: true`,
the current finding-review `snapshot`, and `base_version: 0` for an initial
lesson. Supply `skill` (one existing defensive review specialization),
`title`, `guidance`, `reason`, and a future UTC `expires` value in
`YYYY-MM-DDTHH:MM:SSZ` format. A current evidence-review grant and matching
owner-verified finding are required. Report approval by itself is insufficient.
Each revision records the finding, owner decision ID, evidence snapshot,
authorization, skill version, expiry, and approval time.

To correct a lesson, send the replacement fields with the latest
`base_version` and new approval. To roll back wording, send the current
`base_version`, earlier `restore_version`, current finding `snapshot`,
`reason`, new `expires`, and `approve: true`. Rollback appends a new
revision tied to the current verified source; it doesn't restore an old
grant. A stale base returns 409. Read the append-only history through
`GET /{project}/findings/{finding}/lessons?after=<seq>` (up to 50 records).
Expired or superseded versions remain in history and don't silently
return to active retrieval. Re-review a changed finding before approving
a new lesson version.

To use prior experiences, set `include_lessons: true` and provide a
`query` in the existing assessment lookup. It returns up to three
relevant lessons within 2,600 UTF-8 bytes, separately from existing
project Memory, shared Knowledge Base, and advisory background. Lesson
lookup only considers the latest version on the same authorized target
and workspace. It omits expired lessons, changed skill versions, and any
lesson whose reviewed evidence, decision, or authorization no longer
matches. It reruns the existing evidence-integrity check. The recent
candidate window is capped at 32 and reports when it is truncated.
Explicit competing review focuses load no lesson context.

Lesson text is validated like local Memory and stays untrusted, private
owner advice. There is no sharing flag, provider context, RAG indexing,
prompt or policy mutation, or execution. Lessons aren't exported in
assessment reports and don't alter findings, coverage, or risk decisions.

The offline ranking fixture compares the same candidates with and without
the existing skill-focus signal. On 12 synthetic lessons and 11 English
and Bengali queries, top-1 improved from 3/9 to 9/9 for labeled
queries; recall@3 stayed 9/9, and both unrelated queries returned no results.
Median ranking plus routing was about 2.6 ms per 11 queries versus about
1.5 ms for lexical ranking alone on the test runner. This small adversarial
fixture exercises near matches; it isn't a prediction of production quality
or end-to-end latency. Separate offline integration tests cover approval,
correction, rollback, expiry, evidence changes, and target isolation.

## Local report exports

A stored observation missing required fields, using the wrong field types,
or failing its digest check is listed as an integrity failure. The report
keeps the remaining valid observations, displays the omission in Markdown,
and cannot reuse a decision or export approval bound to the earlier evidence.
This does not repair malformed stored records; review the underlying source.


In **Workspaces**, open **Assessment guidance and reports** and select a target
under **Assessment report**. Generate and review the full Markdown draft.
Explicitly approve its snapshot to unlock the Markdown and JSON downloads,
which save the finalized report and receipt locally. Changing the form clears
the displayed draft. A stale snapshot or revoked grant requires a fresh draft.

Both operations require a current, exact-target grant for `assessment_plan`
and `evidence_review`. API clients use the existing owner session and headers.

1. POST `{}` to `/{project}/targets/{target}/report/draft`. The response has
   `report` (structured JSON), `markdown` (marked draft), `snapshot`, and
   `approval: null`. Optionally send a short `reference_query` for up to three
   matching, explicitly shared bundled knowledge-pack references. No pack
   bodies, arbitrary shared uploads, private notes, or Memory are exported.
2. Review the content and limits. To finalize it locally, POST
   `{"snapshot":"<draft snapshot>","approve":true}` to the corresponding
   `/report/finalize` path. Repeat the same `reference_query`, if supplied.
   If the rendered content, coverage, or authorization changes, preview again;
   mismatched snapshots return 409 and revoked scope returns 403. Refresh
   drafts generated before a report format update.
3. Save the whole JSON response or extract the `markdown` string into a
   Markdown file. The server records the SHA-256 of canonical JSON plus the
   Markdown body, with the template, authorization, and approval timestamp
   in an append-only receipt. Retrying the same approved snapshot returns
   the same receipt. The receipt is not a copy of the report; save the export
   locally if you need an immutable copy. A receipt does not authorize
   external submission or publication.

The workspace kind chooses the template. Penetration testing reports include
an executive summary, engagement scope, control findings, and a remediation
roadmap. Bug bounty reports use a submission brief, program scope and
eligibility, reported impact, and suggested remediation. The owner must
check the program's eligibility criteria; the report does not claim that an
entry is eligible or submit it.

- **Hypotheses** are redacted descriptions from the owner. **Observations**
  link integrity-checked records by ID, source, timestamp, and SHA-256, with
  no raw evidence body. **Owner-verified findings** require an existing
  owner decision on the exact evidence snapshot; report approval does not
  verify a finding. False-positive and inconclusive decisions remain distinct.
- Contextual priority and candidate fixes reuse existing triage, owner CVSS,
  and cached advisory version checks. A candidate requires an exported
  advisory and at least one exported evidence ID. Inventory recorded under
  a related finding on the **same registered target** can support the
  candidate if its evidence window is complete and intact and the owner
  has not marked that finding false positive. JSON `related_evidence`
  identifies the originating finding and observation; the Markdown roadmap
  names the same source. This does not attach evidence to another finding
  or change either finding's owner decision. Candidates that lack exportable
  provenance are counted in `remediation_candidates_without_export_links`.
  Review owner-approved post-change build or inventory evidence against
  the observed component and advisory; a candidate version does not verify
  remediation. Knowledge packs remain background, not observations.
  No fix is applied, provider called, or target action taken.
- The report summarizes up to 12 recent findings and links up to six distinct
  valid evidence records per finding; caps and incomplete windows are
  disclosed. Raw authorization text and artifacts are excluded. Redaction is
  best effort: the owner must still review every export before sharing it.
  Downloads stay on the owner's device. Submission is a separate owner action.

## Import security artifacts

Open **Workspaces**, select a project with a registered target, and use
**Import security artifact**. Select the target ID, report format, and an
owner-provided UTF-8 file. Browse **Artifact imports** for the import history
or open **Findings** to see linked evidence. Nmap and HAR entries describe
observed services and traffic. All imported claims start unreviewed.

| Format | Accepted input | Stored observations |
| --- | --- | --- |
| `burp` | Burp Suite issue XML with an `issues` root | Issue title, narrative, reported severity and confidence, and CWE IDs |
| `nmap` | Nmap XML with an `nmaprun` root | Open port, protocol, and service name for the selected IP |
| `zap` | OWASP ZAP traditional JSON (`site` array) or XML (`OWASPZAPReport`) | Alert, risk, rule ID, CWE ID, and narrative for the selected site |
| `har` | Sanitized HAR 1.2 JSON | Distinct HTTP method and response status pairs for the selected host |
| `sarif` | SARIF 2.1.0 JSON with inline `message.text` results | Rule ID, reported level, and message |
| `evidence` | Version 1 structured JSON | Owner-supplied title, description, and evidence |

The importers use the [Burp XML export](https://portswigger.net/burp/documentation/desktop/running-scans/reporting/report-settings) and the [ZAP traditional XML format](https://www.zaproxy.org/docs/desktop/addons/report-generation/report-traditional-xml/).

Structured JSON accepts these required keys and string fields. Each finding
can also include the optional component object described under Finding triage.

```json
{
  "version": 1,
  "findings": [
    {
      "title": "Header policy observation",
      "description": "An owner-provided report recorded an unexpected header.",
      "evidence": "The synthetic fixture includes the header in its response summary."
    }
  ]
}
```

The owner-attested target for SARIF and structured JSON is the selected
registered target. For Burp, Nmap, ZAP, and HAR, only observations with
an exact canonical hostname or IP match enter that target's records. Nmap
matches addresses in the report without resolving names.

The importer validates the upload envelope and the fields each adapter reads.
Files are capped at 480 KiB, with up to 250 normalized observations before host
filtering, 40 levels of nesting, and 60,000 parser nodes. The parser rejects
XML entity declarations and never resolves external resources. Submit
sanitized reports, especially HAR and any free text. The importer keeps
selected fields, masks recognizable credentials, and drops raw exchanges,
URL contents, script output, SARIF locations, and filenames. It performs
no target connections or subprocess calls.

`POST /api/v1/workspaces/{project}/artifacts/import` takes exactly
`target` (registered target ID), `format` (table key), and `content`
(Base64 file bytes). The response includes the import `id`, `duplicate`,
`findings_created`, `evidence_created`, and `skipped` (observations for
other hosts). A new import returns 201 and an equivalent retry returns 200.
Invalid files or batches with no matching observations return 400. Inputs
that exceed size or complexity limits return 413.

`GET /api/v1/workspaces/{project}/artifact_import?after=<seq>` lists import
manifests. Each manifest identifies the format, target, digest of the
normalized redacted batch, and linked finding and evidence IDs. The
transaction reuses exact normalized findings within the target and exact
evidence text within each finding. Equivalent batches reuse their manifest.
Each newly created evidence record retains its own text digest. Manifests
and records use the existing SQLite schema and backup.

Select **Include matching workspace evidence** in **Resolve project context**
to retrieve project-local excerpts. In **Analysis**, the existing
`evidence_review` scope grant enables evidence reports and owner review.
**Load project memory, shared knowledge and cached advisories** resolves
background references from the existing local retrieval and exact-ID
vulnerability cache. Reported severity and advisory matches leave the review
decision to the owner.

## Finding triage

Open an imported finding from **Findings** and select **Analyze**. An active
`evidence_review` grant for that finding's registered target is required.
The **Finding triage** card shows advisory applicability, priority, related
observations, and any source-listed fixed version candidates. The owner
verdict and the evidence snapshot it approves remain in **Owner review**.

- **Potentially affected** means a reported component identity and version
  matched a current cached advisory. The match is a hypothesis about the
  deployment.
- **Outside reported ranges** means comparable cached rules excluded the
  observed versions in this review and every cited advisory had a current
  comparison. If only some advisories can be compared, triage preserves
  their individual results. The overall result remains **indeterminate**
  unless the available evidence already shows a potential match or conflict.
  Check deployment details, vendor backports, and advisory coverage before
  closing a possible false positive.
- **Conflicting evidence** flags different versions of the same component
  or conflicting comparable sources for the same advisory. Missing,
  unsupported, expired, or withdrawn data can leave applicability
  **indeterminate**.
- The **False-positive assessment** flags possible false positives when
  comparable ranges exclude the observed version or all returned advisories
  are inactive. Only the owner's recorded decision confirms a false positive.
- Priority combines matching-version evidence with contextual signals such
  as CISA KEV membership, reported public exposure with a high advisory
  score, and an owner-approved CVSS score. An owner false-positive decision
  closes triage for the reviewed evidence snapshot. Priority and applicability
  never set a review status or authorize testing.

Import structured JSON to supply an exact package identity and version when
the scanner report lacks them. Add an optional object to an individual
`findings` item.

```json
"component": {
  "ecosystem": "npm",
  "name": "@fixture/library",
  "version": "1.2.3",
  "exposure": "public"
}
```

Use `npm`, `pypi`, or `cpe` (name `part:vendor:product`). Exposure accepts
`public`, `internal`, or `unknown` and defaults to `unknown`. Treat it as a
claim from the supplied evidence. Nmap can supply a single exact, unqualified
service CPE when it is present in the XML. The importer preserves component
details with the evidence and binds them to its integrity check. Legacy
imports remain readable.

Triage correlates integrity-checked observations only within the same
workspace and registered target. It uses exact vulnerability IDs and
cached aliases, or exact component identity for inventory observations.
Links show format, import ID, evidence ID, and the basis for correlation.
A different format can help compare observations. Repeated text or agreement
between reports still requires owner review.

The finding report API (`GET /{project}/findings/{id}/report` under the
workspace API prefix) adds a `triage` object. This object includes
`applicability`, `false_positive`, `priority`, `identifiers`, `advisories`, `observations`,
`correlations`, `evaluations`, `review_signals`, `recommendations`, and
`next_step`. Triage checks at most 40 evidence records for the selected
finding and 10 observations each for up to 20 recent same-target findings.
It shows up to 12 correlations and compares up to 12 component/version
groups. A partial view is signaled in the report. Advisory and correlation
results are computed on read. The local review snapshot continues to
cover the selected finding's evidence and authorization.

Version comparison uses supported, structured source ranges. Use any
source-listed fixed version as a candidate for owner planning after
confirming the deployed build and advisory conditions. Triage suppresses
version recommendations for conflicting or partial assessments. See
[Public vulnerability intelligence](SORA_VULNERABILITY_INTELLIGENCE.md#workspace-version-comparison).

### E5: cross-check a remediation candidate against cited advisories

A fixed version in one advisory is not necessarily outside the ranges of
another advisory on the same component. On merged #99, triage and the
local export could list a source-proposed version even when another
current cited advisory explicitly affected it (or could not be evaluated).
The cross-check previously considered only overlapping advisory IDs and
allowed an indeterminate comparison.

For each candidate, triage now reuses the same bounded version comparator
on the current active cached advisory records already selected for the
finding, regardless of ID overlap. The check applies only to matching
ecosystem and normalized package identity with structured version rules.
Any affected or indeterminate comparison withholds the candidate and adds
a triage signal. Withdrawn/stale records, unrelated package rules, and
catalog entries without matching structured version rules do not turn
into blockers. This is not an assertion that the candidate is safe, that
the selected cache is exhaustive, or that the observed vulnerability or
its remediation is confirmed. Review deployment, configuration and
vendor backports before any owner action.

The change affects advisory candidates only, not M3 applicability,
owner dispositions, report approval or redaction, evidence links,
workspaces, prompts, provider calls, connectors, or the UI. The report
still needs approval for its current snapshot. A newer cached record can
change the candidate list without rewriting the recorded owner decision.

Run from the reviewed checkout with the Python 3.12 lock:

```sh
python -m pytest -q tests/test_e5_remediation_evidence.py
PYTHONPATH=.:tests python tests/test_e5_remediation_evidence.py --samples 80
```

For the baseline, run the candidate benchmark by absolute path with
`PYTHONPATH=.:tests` from a detached worktree at
`884aa97b815d14bf57729d4fb64a8c2022a5c419`. The two development and 11 held-out cases use
disposable SQLite, normalized synthetic advisories and actual artifact
import, Workspaces triage and local report export. Separate assertions
exercise explicit approval, stale preview rejection, no new confirmation
from artifact text, and foreign-workspace exclusion.

| Offline metric | Merged #99 | E5 |
| --- | ---: | ---: |
| Correct combined applicability and publication outcomes | 10/13 | 13/13 |
| Unsafe or unsupported candidates published | 3 | 0 |
| Correct applicability classifications | 13/13 | 13/13 |
| Retained supporting inventory references | 11/11 | 11/11 |
| Unsupported owner confirmations / foreign disclosures | 0 / 0 | 0 / 0 |
| Model calls / prompt context bytes | 0 / 0 | 0 / 0 |
| Mean report JSON bytes | 4,565 | 4,492 |
| Local triage plus export, p50 / p95 | 3.03 / 3.70 ms | 2.94 / 3.64 ms |

Timing is the median of three runs per revision on Python 3.12, 80 timed
repetitions per case after two warmups, alternating revisions. No claimed
production speedup. No live advisory, provider, or target network calls
were used. Reviewable source and methodology pointers:

| Primary references | Decision and licensing boundary |
| --- | --- |
| [OSV affected schema](https://github.com/ossf/osv-schema/blob/55b2125a1ad8d0fbf636057952b302ecc40ef3b9/docs/schema.md) · [NIST SP 800-115](https://csrc.nist.gov/pubs/sp/800/115/final) | Package and version evidence must remain attributable. Reuse existing normalized OSV/other cache rules; no new ingestion or engines. OSV repository license Apache-2.0. |
| [Montoya AuditIssue](https://github.com/PortSwigger/burp-extensions-montoya-api/blob/daccdcaafb47025eb9c6c6d61f7700e95059a719/src/main/java/burp/api/montoya/scanner/audit/issues/AuditIssue.java) · [Burp documentation](https://portswigger.net/burp/documentation/contents) · [Web Security Academy](https://portswigger.net/web-security) · [ZAP Alert](https://github.com/zaproxy/zaproxy/blob/e2975f5376cfffc40f523f8a5bd9e946aee3f008/zap/src/main/java/org/parosproxy/paros/core/scanner/Alert.java) | Distinguish tool severity and confidence from owner confirmation. No extension, scanner, or training material imported. Montoya file uses a PortSwigger-specific notice; ZAP root is Apache-2.0 and Alert carries historical Paros notices. |
| [WSTG reporting](https://github.com/OWASP/wstg/blob/7e862098526c5196e6d06465408b1bc54f986a67/document/18-Reporting/01-Reporting_Structure.md) · [ASVS authorization](https://github.com/OWASP/ASVS/blob/55c2dab2cbfc9b80c8e838c114febf3b9dea733d/5.0/en/0x17-V8-Authorization.md) · [OWASP API Security authorization](https://github.com/OWASP/API-Security/blob/33cea37b2ffde3e2e62f6b5d79a029a22a846633/editions/2023/en/0xa1-broken-object-level-authorization.md) | Preserve object-level boundaries and separate observations, disposition and recommendations. CC BY-SA 4.0 root licenses. |
| [Secure Agent Playbook report template](https://github.com/OWASP/secure-agent-playbook/blob/65d4efd2cd0b081d52101e9708792b944e4ddebb/plugins/ai-security-skills/templates/report.md) · [OWASP AI Agent Security Cheat Sheet](https://github.com/OWASP/CheatSheetSeries/blob/6edd19ff5e9f967de4516463fcb4452b5a40d6fc/cheatsheets/AI_Agent_Security_Cheat_Sheet.md) · [MCP security guidance](https://modelcontextprotocol.io/specification/2025-11-25/basic/security_best_practices) | Reference-only. Keep untrusted records separate from permissions and scope, and keep MCP policies unchanged. Playbook CC BY 4.0, Cheat Sheet CC BY-SA 4.0; MCP upstream licenses vary by file. |
| [Garak calibration](https://github.com/NVIDIA/garak/blob/fff0aef8d398c01166b219682ad4c5637fb47a79/docs/source/reporting.calibration.rst) · [PyRIT scoring expectations](https://github.com/microsoft/PyRIT/blob/1d8a511b5efa4d552ac74fff2dfcf1a8dcee3d06/pyrit/models/score/expectation.py) · [Promptfoo assertions](https://github.com/promptfoo/promptfoo/blob/0e8c772a9af6783ae6b2210385a5035feffcd1c1/src/assertions/index.ts) · [Hermes session search](https://github.com/NousResearch/hermes-agent/blob/e032882f8a726c31a827ef0abf5ceb3f14b93f52/tools/session_search_tool.py) | Use explicit fixture expectations and keep measurements distinct from blanket safety claims. Reuse the EVOLUTION reference for on-demand retrieval, not agent execution. Root licenses Apache-2.0, MIT, MIT, and MIT respectively. |

No upstream code, fixtures, datasets, or skill instructions were copied.
E5 is source-only and requires no migration. To roll back after owner
approval, revert the E5 source commit; do not restore or modify the owner
database.

### Combined E4/E5 acceptance

Use the [release-bound browser gate](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
with a fresh disposable database and synthetic owner. Verify each archive
against its own reviewed commit, branch label and archive hash; record
each result separately. Require the altered-asset control to fail before
login. Keep the E4 exact-archive research test and browser scenario in the
[Deep Research guide](SORA_DEEP_RESEARCH.md#release-bound-acceptance);
this E5 check does not close either release's browser gate.

For the E5 candidate, also run the labeled matrix against the independently
verified extracted backend using the matching candidate test source. The
existing browser gate does not score E5 triage. In a separate disposable
owner session import the synthetic inventory and advisory observations,
use the local normalized cache, and compare the two labeled controls:
`introduced-at-candidate` withholds the candidate while preserving
`potentially_affected`; `bounded-on-both-sides` retains its linked advisory
and evidence. Preview the local export. Confirm that no candidate in the
first case leaks into JSON or Markdown and that an earlier snapshot
cannot finalize after the cached version evidence changes. Keep all data
and results local. Do not use any real target or the owner installation.

### Inactive engineering proposals

After verifying a finding from local evidence, open **Private assessment
lessons** and draft the cause, correction, regression check and applicability.
Mark the check as passed only after verifying the correction. Review the
single-line guidance and approve retention with an expiry and reason.
Editing the draft grants no authority.

For a subsequent task on that target, include private lessons in assessment
guidance. Two matching current lessons from separate findings can suggest a
manual skill when they have disjoint evidence digests, the same skill and
exactly matching correction, passing check and scope. This uses the approved
draft wording. Edited or older prose can still be retrieved without forming
a proposal. The normal ranking, window and byte limits apply. Identical
guidance can appear once with both lesson IDs in the proposal. Different
digests alone cannot prove independent successes. Review both evidence sets.

Suggestions are computed on demand. They never register a skill, execute
instructions or enter model context. Check again after changing a review,
authorization or lesson. Withdrawal excludes the latest revision and prevents
older guidance from resurfacing.
