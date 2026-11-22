# Architecture

| Layer | File | Responsibility |
| --- | --- | --- |
| CLI | [entry point](../../app/__main__.py) | Accept scope and input paths, validate submission keys, start a unique thread, prompt for reviewer and decision, emit JSON status to stderr and draft to stdout. |
| Core | [config](../../app/core/config.py), [models](../../app/core/models.py) | Read regular UTF-8 JSON files up to 64 KiB and define input, approval and graph state. |
| Security | [scope](../../app/security/scope.py) | Share exact asset ID validation. The [policy engine](../../app/security/scope_policy.py) loads and evaluates local v1 scope rules. |
| Workflow | [review](../../app/workflows/review.py) | Orchestrate scope, decision and draft nodes. |
| Reporting | [report](../../app/modules/report.py) | Render the draft with self-reported reviewer, UTC timestamp and unverified observation. |
| Providers | [namespace](../../app/providers/__init__.py) | Placeholder for optional integrations. |
| Configuration | [scope sample](../../config/scope.example.json), [submission sample](../../config/review.example.json), [environment template](../../.env.example) | Provide local samples. The CLI does not load the environment template. |
| Tests | [review suite](../../tests/test_review.py) | Test out-of-scope stop, three malformed allowlists and four approval outcomes. |
| Dependencies | [manifest](../../requirements.txt) | LangGraph, pytest and Pydantic version ranges. |

## Workflow and state

`START → check_scope → human_review → draft_report → END`. Unknown asset IDs and blank or invalid observations stop before review. The review interrupt exposes the asset and sanitized observation. The CLI resumes the same thread using a decision with a strict Boolean and a printable nonblank reviewer name. Declined or invalid decisions end before drafting. State carries asset ID, observation, status and optional approval and draft. InMemorySaver retains checkpoints during the process only.

## Phase 02.1 security boundary

The public review interface accepts fresh submissions and resume-only commands on the same pending thread and asset. It serializes calls, rejects thread reuse, strips unrelated resume fields, and disables tracing around graph calls. The LangGraph implementation remains private. InMemorySaver is process-local. An accepted decision indicates operator input with a self-reported reviewer, with no identity authentication.

The [redactor](../../app/security/redaction.py) masks recognized credential labels and token formats and removes terminal control characters before graph invocation. Reports also sanitize their fields directly. Unsupported formats, encoded secrets and unusual quoting may escape detection. Input files remain unchanged. Use pre-sanitized evidence. The CLI accepts operator-selected paths.

JSON loading rejects duplicate keys at every nesting level, malformed UTF-8 JSON and nonstandard numeric constants. The CLI emits structured categories and fixed validation reasons without exception payloads. Unexpected errors return exit code 1. Blocked, denied or cancelled runs return 2. The [hardening suite](../../tests/test_hardening.py) checks redaction, checkpoint history, malformed inputs, safe errors and approval paths.

## Phase 03 scope policy

ScopePolicyLoader reuses strict local JSON loading and adapts allowlist-only legacy objects to v1. ScopePolicy validates version, fields and exact IDs with ScopeValidator. ScopeDecisionEngine uses immutable sets for membership and emits allowed, invalid_asset_id, excluded_asset or unknown_asset with the policy version. Invalid policies stop before a decision or graph creation.

The workflow wrapper checks scope before checkpointing. The LangGraph scope node applies the same decision engine before human review. A valid scope decision appears in the preview and final CLI status. Rejected assets never reach the approval prompt. Version 1 is the supported schema version. All data is supplied locally, and the policy engine opens no network connections. See the [versioned example](../../config/scope.versioned.example.json) and [scope tests](../../tests/test_scope_policy.py).

## Phase 04 · Approval audit

The CLI verifies SQLite before prompting. Valid decisions are appended before the graph can route to drafting. The record and chain head commit atomically. Verification checks the SQLite structure, chain links, sequence and head. The graph factory accepts an audit store for persistent operation. Callers omitting it use the in-memory interface. Pending graph state stays in memory.

## Phase 04 finalization verification · 2026-11-21

The finalization run passed all 56 pytest cases, compiled 14 Python files and found no broken dependencies. Separate CLI checks passed approval, denial and cancellation. A reopened audit verified two stored decisions. Deliberate digest corruption returned a blocked audit status. Credential-pattern scanning found no matches in the proposed source, configuration and documentation files.

The SQLite chain detects changed records and head inconsistencies. It has no external trusted anchor. Full-chain rewrites, whole-database replacement and deletion before a new process starts require independent trusted backups to detect. Verification also acquires a write transaction. Initial schema creation is not an atomic publication across processes, so concurrent first use or a crash during initialization may leave an unusable file and require operator recovery. A committed approval followed by report failure requires a new review operation. Automatic resume and repair are not implemented.

Local HEAD and the independently read GitHub main both pointed to e91d7aa42e2d5d9106ef0cc60eff6ea5efc9bedd. Phase 04 changes remain uncommitted. Work Mode mounts Git metadata read-only. GitHub is private. Phase 05 has not started.

## Phase 05 · Local audit checkpoints and recovery

Phase 05 uses CheckpointAudit as an opt-in ApprovalAudit adapter. A versioned canonical count and digest are compared under the SQLite writer lock. A temporary file is synced and atomically published before SQLite commits. Both resources cannot commit atomically together. A crash after publication and before commit blocks future use. SQLite backup snapshots are validated against the current checkpoint before exclusive publication.

Checkpoint mode resolves the checkpoint path and takes an exclusive Linux `flock` on a persistent sibling lock file before opening the SQLite transaction. The lock remains held through commit or rollback and SQLite connection close. Enrollment, verification, writes, backup and recovery share this ordering. Lock failures stop the operation. The lock is advisory and assumes a protected directory, a filesystem with working flock semantics, and cooperating callers. Keep one active writer database per checkpoint, and avoid checkpoint hard-link aliases. See the README for recovery cutover.

## Phase 06 · Durable authenticated review

The Linux socket service derives the caller UID through SO_PEERCRED. The service-owned Phase 05 ledger stores versioned request and decision events. The same lock guards validation and the one-time decision write. Sanitized evidence is a private local file verified against the ledger hash. The durable service resumes domain state and does not serialize the LangGraph runtime.

## Phase 07 · Offline structured assessment

The intake wrapper checks the exact local asset against scope v1, then normalizes and redacts the bounded local evidence before checkpointing. Scope rejects exclusions, unknown assets, malformed IDs and repeated IDs within each policy list. The existing graph checks scope again and routes successful Phase 07 intake through `assess_evidence` before `human_review`. The mock classifies a narrow operator-declared inventory condition and labels it unverified. Terminal provider errors stop the graph. Only an approved decision committed to the existing audit ledger permits the draft node. The audit binds the assessment preview and policy hashes. The timestamp records processing time, since original collection time is unknown.
