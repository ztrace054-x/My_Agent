# Decisions

| Decision | Reason | Alternatives considered | Consequences |
| --- | --- | --- | --- |
| Use the owner-confirmed canonical directory | Keep the editor and AI on the same files | The earlier Phase 01 directory was inspected separately | Resolve the current path before editing. |
| Use local JSON and exact allowlist matches | Keep inputs reproducible and review scope explicit | No formal alternatives recorded | Empty or malformed scope blocks the run. |
| Isolate rule and report logic from orchestration | Scope and rendering can be exercised with standard Python | No formal alternatives recorded | Full pause and resume still require LangGraph. |
| Use human approval and in-memory checkpoints | Keep the CLI flow explicit and local | Durable storage remains future work | Checkpoints disappear at process exit and reviewer identity is self-reported. |
| Defer provider calls | The sample can be reviewed locally without credentials | Optional provider integration is proposed | The environment template is reserved and no live provider is configured. |
| Close Phase 02 for local synthetic samples | Runtime acceptance passed and the current contract is local review | Adding redaction in this audit would change output behavior | Keep observations sanitized and propose separately tested redaction before real evidence use. |
| Harden at the workflow boundary | LangGraph can checkpoint input before the first node | Sanitizing only in a node or report would leave earlier copies | Sanitize before invocation and limit the public graph interface to start and resume. |
| Use v1 exact local policy with exclusion precedence | A policy denial must stop review deterministically | Preserve allowlist-only files through an adapter | Unsupported versions fail closed and human approval stays separate. |
| Persist valid decisions before drafting | Approval and accountability survive restart | In-memory decisions alone | SQLite transactions keep the chain and head consistent. A trusted backup is needed to detect whole-database replacement. |

## Phase 05 · Local audit checkpoints and recovery

Use a separately protected local checkpoint and explicit enrollment. Preserve the Phase 04 interface for compatibility. Require an exact checkpoint match to recover to a new destination. Do not rewind or regenerate a checkpoint on mismatch.

## Phase 06 · Durable authenticated review

Use Linux peer credentials and a server-owned allowlist. Use one checkpoint-protected ledger per durable deployment. Keep the legacy mode separate and require explicit initialization of a fresh service store.

## Phase 07 · Offline evidence processing

The previous roadmap listed no Phase 07 design. This phase extends the existing review graph with a bounded local inventory intake and mock assessment. Scope v1 supports exact local IDs and exclusions. Unknown policy fields fail closed. The CLI performs no network operations for evidence or assessment. The optional CLI request ID binds one committed decision per audit ledger. A restarted pending review must be submitted again. The Phase 06 socket protocol retains its existing request schema.
