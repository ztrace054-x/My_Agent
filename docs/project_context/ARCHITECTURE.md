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
