# SORA SQLite backup and recovery

## Inventory and scope

| State | Location | Recovery treatment |
|---|---|---|
| Conversations, messages, events, model usage, owner memory, knowledge chunks and search index | `MY_AGENT_DB`, default `~/.local/share/my-agent/conversations.sqlite3` | Included. Evidence delivered in a conversation is part of its messages. |
| Owner password verifier and salt, session digests and expiry, login failure records | `.sora-auth/<conversation-database-name>.sqlite3` beside the database | Included. The owner record and failure records are preserved. All restored sessions are deleted. |
| SQLite WAL, shared-memory and journal files, application lock, proxy lock, proxy socket | Beside the corresponding database or under `.sora-auth` | Runtime artifacts. SQLite incorporates committed WAL data into each snapshot. Do not copy sidecars onto a restored database. |
| Groq quota-stop marker | `${XDG_STATE_HOME:-$HOME/.local/state}/my-agent/groq-quota-stop` | Outside the database pair. Preserve or re-establish the operator's quota-stop decision separately before enabling that provider. |
| Original knowledge source files, environment settings, TLS configuration and provider credentials | Owner-managed locations | Back up separately with appropriate access restrictions. Indexed knowledge is included, but source files and secrets are outside this backup. |
| Review service's audit ledger, checkpoint, and evidence files | Independent review service state | Use the separate review service backup and recovery procedures. |

## Backup and verification

Run with the same dedicated OS account and hash-locked Python 3.12 environment used for SORA. Use a private directory on a local Linux filesystem that supports SQLite locking and atomic no-replace rename. Set `MY_AGENT_DB` if the service uses a nondefault database.

1. Stop the trusted proxy and send SIGTERM to the conversation service. Wait for it to exit before starting backup. See [SORA operations](SORA_OPERATIONS.md). Stop memory, knowledge, owner-management commands and any other process that can write either database. Prevent automatic restarts and check the supervisor and database users before proceeding.
2. Create a private backup parent outside every Git worktree. Choose a new name for each backup.

```sh
umask 077
install -d -m 700 "$HOME/sora-recovery"
python -m app.conversation.backup create --quiesced \
  --output "$HOME/sora-recovery/backup-2026-11-29T040000Z"
python -m app.conversation.backup verify "$HOME/sora-recovery/backup-2026-11-29T040000Z"
```

The confirmation flag records the operator's quiescence check. The command also takes SORA's exclusive process lock and acquires immediate SQLite transactions on both source databases before copying either. A running SORA instance or active SQLite writer blocks creation. The command cannot determine whether a supervisor or external proxy will restart later. Keep them stopped until backup completes. The two snapshots are taken with writes excluded, not as a cross-database live transaction.

SQLite's backup API copies committed data into standalone files. The tool verifies schema versions, required tables and columns, owner records, `integrity_check` and `foreign_key_check`. It records UTC time, database versions, row counts, byte sizes and SHA-256 digests in `manifest.json`. It flushes the staged files and publishes the directory by atomic no-replace rename. Staging directories have a reserved prefix and verification refuses them. Verification and restore reject manifests larger than 16 KiB rather than validating only their prefix. A nonempty source rollback journal requires separate SQLite recovery before backup.

Backup and restore directories are owner-only and files are created in mode 0600. Existing destinations, symlinks, parent traversal and Git worktree destinations are rejected. SHA-256 detects accidental changes when the manifest is trusted. It does not prevent an attacker from replacing both the database and its manifest. The files contain private data and password verifier material. Keep access restricted even after session expiry.

## Restore and cutover

Keep the production service and proxy stopped during cutover. Select a verified backup on trusted storage and restore to a new private path.

```sh
python -m app.conversation.backup verify "$HOME/sora-recovery/backup-2026-11-29T040000Z"
python -m app.conversation.backup restore "$HOME/sora-recovery/backup-2026-11-29T040000Z" \
  --output "$HOME/sora-recovery/restore-2026-11-29T041000Z"
```

The restore verifies the inputs, rechecks the copied bytes and metadata, runs the normal startup repair on the copy, then revokes every saved session before publishing. A streaming turn becomes interrupted and retains its persisted partial output; no provider request resumes. Completed conversations and the existing owner password remain usable. Backup files and the original live database are preserved. The utility does not create a new owner or change the password.

Before cutover:

- Confirm the service uses the restored `conversations.sqlite3` through `MY_AGENT_DB`. Keep the old database and the backup intact.
- If needed, revoke again on the restored copy: `MY_AGENT_DB="$HOME/sora-recovery/restore-2026-11-29T041000Z/conversations.sqlite3" python -m app.conversation.auth revoke`. Raw or manually copied auth files must have sessions revoked before use.
- Start on isolated loopback with provider calls disabled or mocked. Check `/api/v1/health`, then confirm the old session is rejected, the original owner can sign in afresh, and representative completed conversations, interrupted state, memory and knowledge are intact. Health alone is a liveness check.
- Verify the private proxy settings before reconnecting it. Roll back by stopping the service, selecting the original database, and revoking sessions there before exposing it again. Account for any new writes made after cutover.
- If any validation fails, preserve the original and the selected backup. Use a new restore destination for another attempt. Interrupted commands may leave reserved staging directories that are not valid backups. If publication reports an I/O failure, inspect and verify the destination before retrying; a rename may already have completed before a directory flush failed.

## Retention and recovery objectives

Choose a backup frequency and retention schedule based on acceptable data loss, deletion obligations and storage capacity. Retain multiple verified generations, keep an encrypted off-host copy with restricted access, and test restoration of a copied generation regularly. Keep a trusted manifest or authenticated archive separately when tampering is in scope. Avoid Git, public file shares and unencrypted transfers.

Run the synthetic timing rehearsal with `python -m pytest -q -s tests/test_conversation_backup.py::test_synthetic_recovery_rehearsal`. It measures snapshot, verification, restore and loopback health timing and exercises a write after the backup point. A single workstation rehearsal does not establish production RTO or RPO. Production recovery time also includes incident detection, off-host retrieval, key access, operator checks and cutover. Production data loss depends on the age of the newest successful verified backup.

Recorded local rehearsal on 29 November 2026: 250 completed chats and one interrupted chat, with 502 messages, 250 usage records, one owner memory and one knowledge document. The SQLite files totaled 458,752 bytes, and the backup plus manifest totaled 459,557 bytes. Creation took 16.2 ms, verification 5.8 ms, restoration 18.9 ms, and restoration through the loopback health response 22.6 ms. One subsequent chat and its two messages were absent from the restored copy, as expected. These local timings exclude production cutover steps.
