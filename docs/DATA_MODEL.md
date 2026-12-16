# SORA data model

The conversation service uses one SQLite file for chat, model usage, memory, and knowledge. Owner authentication, skill execution, and review approval audits use separate SQLite files. This inventory lists application tables and the knowledge search index. SQLite-managed internal tables are omitted.

## Conversation database

The server opens `MY_AGENT_DB`, defaulting to `~/.local/share/my-agent/conversations.sqlite3`. `app.conversation.store.Store` creates the base schema at `user_version=1`, rejects other existing versions, and runs additive schema creation at startup. It adds `model_usage.task_category` when absent and marks unfinished streams as interrupted.

### Chat and model usage

- `chats` — `id`, `title`, `created`.
- `messages` — `seq`, unique `id`, `chat`, `request`, `role`, `text`, `time`, `state`, `error`, `provider`, `model`. The request and role identify a message within a chat.
- `events` — `seq`, `message`, `event`, `time`.
- `agent_tasks` — durable owner-stepped plans in the conversation database. A composite workspace/finding foreign key scopes each record. The service stores the original grants, executor instance, deadline, plan state and budgets, and intermediate checkpoints. Startup adds the table transactionally to existing databases. Paired backups include it, and older backups migrate on restore. See [Local agent plans](SORA_BACKEND.md#local-agent-plans).
- `model_usage` — `id`, `message`, `attempt_index`, start and finish times, provider/first-byte/app timings, success, context counts, token counts, `external_calls`, `task_category`.

The server and conversation engine write through `app.conversation.store`. Chat deletion removes its messages and events, and usage rows cascade with message deletion. Automatic age-based pruning is unclear. The same backup includes chat and usage. Operational telemetry events are structured logs from `app.conversation.operations`.

### Owner memory

- `owner_memories` — `id`, `owner`, `project`, `category`, `topic`, `content`, `normalized`, `share`, `source`, created/updated times, `expires`, `version`.
- `memory_terms` — composite key `term`, `memory`; the memory reference cascades on deletion.
- `memory_term_index` — singleton tokenizer-version marker; startup or first CLI use rebuilds only `memory_terms` in one transaction if the marker is absent. Legacy backups still verify and rebuild on restore.
- `memory_audit` — `id`, `owner`, `operation`, `affected`, `time`, plus optional `memory`, `revision`, and `source`. New create/update links cascade on deletion; legacy and aggregate deletion events stay unlinked. No previous memory content is stored.

`app.conversation.memory` owns the schema and writes, including audit rows. `app.conversation.memory_cli` invokes those writes and ensures the schema on the existing conversation database. Expired records are excluded from search. Confirmed deletion removes records and their terms. Automatic purging of expired rows or audit records is unclear. Memory is included in the conversation backup.

### Knowledge base

- `knowledge_documents` — `id`, `name`, unique `source`, `url`, `version`, unique `digest`, `share`, `updated`.
- `knowledge_chunks` — `id`, `document`, `ordinal`, `heading`, `body`.
- `knowledge_pack_retirements` — `document`, `retired_at`. Owner-approved
  suppression for indexed bundled packs; chunks are retained until separately
  deleted. New backup manifests count the table when present; older backups
  without it still verify and the table is created on the next startup.
- `knowledge_index` — FTS5 virtual table indexing `body` and `heading` from chunks, keyed by chunk row ID. Insert and delete triggers maintain it.

`app.conversation.knowledge` owns the schema and writes. `app.conversation.knowledge_cli` invokes approved ingestion, replacement, and deletion, and ensures the schema through the shared local database helper. Deletion cascades to chunks and removes search entries. Automatic expiry is unclear. The conversation backup includes the indexed data. Source files are outside the SQLite snapshot.

## Owner authentication

`app.conversation.auth.auth_path` locates the sibling `.sora-auth/<conversation filename>.sqlite3` file. `app.conversation.auth.initialize` creates the schema. Backup verification expects `user_version=0`.

- `owner` — singleton `id`, `salt`, `verifier`.
- `sessions` — token `digest`, `expires`.
- `failures` — `at` timestamp for login rate limiting.

`app.conversation.auth` writes owner, session, and failure state. Sessions expire after eight hours. A successful login replaces prior sessions, and logout or explicit revocation removes them. Password checks prune failure records outside the 60-second window. The paired backup includes auth as `owner.sqlite3`. Restore revokes all restored sessions.

## Skill execution journal

`skill-execution.sqlite3` lives in the skill state directory. The conversation engine opens it when `SORA_SKILL_STATE_DIR` is set. `app.conversation.skill_execution.Journal` creates and writes the tables with `CREATE TABLE IF NOT EXISTS`. Versioned migrations are unclear.

- `tasks` — operation `id`, `fingerprint`, `skill`, `status`, `cancel`, `result`.
- `audit` — `seq`, `operation`, `event`, `tool`, `timestamp`.
- `conversation_grants` — `operation`, `conversation`, `plan`, `digest`, `expires`.

Grants expire after 15 minutes. Creating a grant clears stored plans on expired grants. Retention of task and audit rows and a separate backup policy are unclear. The paired conversation backup covers the conversation and auth files.

## Review approval audit

The review CLI defaults to `.my_agent/approval-audit-v1.sqlite3`. The review service uses `ledger.sqlite3` in its state directory with a separate `checkpoint.json`. `app.security.audit.create_schema` creates the ledger at `user_version=1`. `app.security.initialization` initializes the checkpointed ledger.

- `events` — `operation` primary key, event `payload`, chained `digest`.
- `chain_head` — event `count`, head `digest`.

`app.security.audit` and `app.security.checkpoint` write the ledger. The checkpointed implementation can make a verified SQLite snapshot. Automatic retention is unclear. The paired conversation backup covers the conversation and auth files.

## Security workspaces

- `security_projects` stores the workspace type, name, ID, and creation timestamp.
- `security_records` stores append-only project records and sequence-ordered history. Its composite parent foreign key keeps linked records in the same project. Record data includes written authorization, Rules of Engagement, plans, findings, and text evidence.
- Startup creates both tables transactionally. The paired backup verifies table shape and row counts when present. Older backups without workspace tables restore with empty workspace tables.

## Backup and restore

`app.conversation.backup` snapshots the quiesced conversation and auth databases and writes a manifest with schema versions, checksums, sizes, and row counts. It verifies schemas, SQLite integrity, and foreign keys. Restore stages a fresh copy, applies normal conversation startup repair, and revokes sessions. `deploy/sora/ops.py` flags archives older than the configured retention threshold for review.

## How to add a new table or column safely

- Update the owning schema creator and add a transactional migration for existing databases. Exercise fresh creation and upgrade, including repeat startup.
- Check backup verification and restore against existing manifests and snapshots. Update schema and row-count checks as needed, and verify older backups still restore or have a documented migration path.
- Run the affected tests in `tests/test_conversation_engine.py`, `tests/test_owner_auth.py`, `tests/test_owner_memory.py`, `tests/test_knowledge.py`, or `tests/test_skill_execution.py`. For recovery changes run `tests/test_conversation_backup.py`. For review ledger changes run `tests/test_audit.py`, `tests/test_checkpoint.py`, and `tests/test_initialization.py`.

### Code citation provenance

The Knowledge Base startup migration adds one nullable
`knowledge_chunks.source_line_start` column in the existing transaction.
The additive schema remains compatible with inserts that name the existing
columns. Newly indexed Python, JavaScript and TypeScript record the file line
where each contiguous normalized span begins; LF/CRLF preserve line numbers.
Old rows remain null and are not reindexed or guessed. The existing
`knowledge_documents.digest` identifies the exact original bytes and changes
with explicit replacement. No owner state or authorization is created by
the migration. Apply it only as part of an independently approved release.

The provenance migration runs in the same SQLite write transaction as other
additive startup changes. In the historical continuity fixture, rejecting its
DDL after an earlier change leaves that earlier DDL and the outstanding
stream untouched. On reopening successfully, old source rows retain null
provenance, the stored reply, Memory, owner session and reviewed lesson stay
available, and normal restart recovery marks the stream interrupted. Older
application code was also rehearsed against a disposable migrated copy for
ordinary read continuity. This does not certify rollback of an owner's
current data or replace a fresh verified quiesced backup.
