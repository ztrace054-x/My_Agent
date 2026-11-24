# ADR 001 · Checkpoint and SQLite crash recovery

Current 08A recovery candidate: see [acceptance results](CANDIDATE-ACCEPTANCE.md) and [recovery protocol](ADR-002-CHECKPOINT-INTENT.md). Earlier results below describe the supplied WIP.

**Status** · Automatic recovery deferred. Existing fail-closed semantics retained.

The advisory lock spans ledger validation, evidence publication, staging the SQLite event, checkpoint publication and SQLite commit. The checkpoint protects against opening a different or older history. Verified backup and restored copies share the same lock and pin.

| Interruption point | Durable state after restart | Current behavior |
| --- | --- | --- |
| Before publishing evidence | Previous valid ledger and checkpoint, possible unpublished temporary file | Previous state remains valid. |
| Evidence published, checkpoint still old | Previous valid ledger and checkpoint, possibly orphaned evidence | Previous reviews remain usable. The new submission has no request event. |
| Checkpoint renamed before directory synchronization | Ledger still old. Checkpoint durability depends on storage and the interruption. | Matching old state verifies. A mismatch blocks service. |
| Checkpoint durably published, ledger uncommitted | New checkpoint and old ledger | Verification fails closed. |
| Ledger committed and checkpoint durable | New matching pair | The operation is durable. A lost client response can leave the outcome ambiguous to the caller. |
| Initialization interrupted | Partial artifacts may remain in the fresh directory | Preserve the directory for diagnosis and initialize a separately verified empty fixture. |

Publishing SQLite first moves the failure window and admits an interval where the database is ahead of the pin. A pending journal with old and new heads introduces ambiguity if an old database copy reappears after commit but before pin finalization. Automatically accepting the old branch in that interval weakens the existing pin and copy guarantees.

A follow-up design must bind recovery to the intended database generation and an independently durable commit decision. It must stage evidence and the proposed audit mutation, verify both chain prefixes, use the same lock for all writers and copies, and define exact cleanup and ambiguous-state rules. Restarting a validated recovery should be idempotent. The migration must prove compatibility with standalone Phase 05 verify, backup and recovery plus Phase 07 audit use. A mismatch without independent proof requires operator intervention.

Preserve the original files. Restore a matching, independently verified ledger, checkpoint, evidence and configuration snapshot into a new private state directory. Confirm the audit head before starting and keep the original state untouched. Repinning a mismatched ledger bypasses the rollback check. Recovery never grants a decision automatically.
