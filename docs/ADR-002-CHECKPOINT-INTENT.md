# ADR 002 · Recovery of a single interrupted audit mutation

Candidate decision, superseding ADR 001 for new checkpointed writes. The steady-state pin and SQLite schema remain version 1. All writers and copy operations must use the existing checkpoint lock. The service owns the private state directory. The audit is locally anchored. A writer controlling both the ledger and pin can replace history.

Before changing the pin, stage one SQLite row and publish its exact canonical payload and digest, intent version, and database device/inode in a private sidecar. File synchronization and directory synchronization precede the next publication. The new pin is the durable commit decision. The database transaction commits before intent cleanup. After acquiring the lock, complete recovery in its own transaction before serving a request or copying a snapshot.

| Pin | Validated SQLite chain | Recovery with valid intent |
|---|---|---|
| Previous | Previous | Discard the uncommitted intent. |
| New | Previous | Append the recorded event, compare the resulting digest with the pinned head, then commit. |
| New | New | Retire the intent without adding an event. |
| Previous | New, or unrelated | Block. Preserve artifacts. |

A missing pin, unrelated database inode, damaged event, invalid SQLite chain, or conflicting pin blocks recovery. Without an intent, existing version 1 verification applies. A historical WIP mismatch has no recovery proof. Preserve it and use a separately verified complete backup. Finalized snapshots remain portable. An in-flight snapshot copied to a different inode requires investigation. The temporary intent contains ledger payloads and must be protected like the ledger. Maximum encoded intent size is 4 MiB. The service publishes evidence first and checks its digest again at review time. A stopped pre-pin submission can leave private evidence behind. The new optional request ID allows an identical retry to reuse that evidence. Quotas still apply.

A retry with the same 32-character lowercase hexadecimal request_id returns the original submission receipt using the authenticated submitter UID and normalized evidence. Its pending field describes the initial receipt. Approval, expiry and draft access always follow the review transitions. Legacy submissions continue to receive fresh IDs. Do not automatically retry a legacy submission after an ambiguous response.

Process exits and fault injection test these transitions. Power loss, nonlocal filesystems and full-system rollback were not tested. Deployment requires a local filesystem that honors SQLite locking, atomic publication and fsync. First enrollment is a separate boundary (F-19). Preserve partially initialized state for diagnosis and enroll a new disposable directory. Never silently enroll an existing unpinned production ledger.
