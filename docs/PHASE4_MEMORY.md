# SORA owner memory

Conversation history remains in chats and messages. It is selected through the existing Phase 3 window. Durable memories are separate. Personal entries belong to Saad and have an empty project scope. Project entries describe a named project. Decision and task entries require a project and can capture rationale, blockers or next steps. No transcript is promoted automatically.

## Owner interface

From the checkout, use the local Python module. The CLI defaults to the same MY_AGENT_DB setting and default SQLite path as the server. Supply --db PATH before the subcommand to target a different existing SORA database. It requires the current OS account to own the database, owner-only file permissions, and an owner-controlled parent directory. There is no HTTP memory-write endpoint. The single-owner CLI fixes the owner to saad; callers cannot choose another owner. This trusts processes running as that OS user.

    python -m app.conversation.memory_cli create decision sqlite-engine --project my_agent --confirm --share-with-model
    python -m app.conversation.memory_cli create personal answer-format --confirm
    python -m app.conversation.memory_cli list
    python -m app.conversation.memory_cli search SQLite --project my_agent --category decision --limit 5
    python -m app.conversation.memory_cli view ID
    python -m app.conversation.memory_cli update ID --version 1 --confirm --share-with-model
    python -m app.conversation.memory_cli delete --id ID --confirm
    python -m app.conversation.memory_cli delete --category personal --confirm
    python -m app.conversation.memory_cli delete --project my_agent --confirm

Create and update prompt privately for content. Use a short stable topic slug per fact or decision. Conflicting topics and equivalent normalized content are rejected within scope. To correct a fact, inspect its current version then update it explicitly. Omit --share-with-model to keep a record local, including on update. A future ISO timestamp with timezone can be supplied via --expires. Updating without --expires clears expiration. Owner listing and viewing include expired entries so they can be inspected or deleted. Search and model retrieval exclude expired entries. No other tools receive memories.

## SQLite and privacy

An additive, transactional schema initializer creates owner_memories, memory_terms and memory_audit when an updated server first opens its database or the owner first invokes the CLI. Existing conversation rows are not converted. The CLI initializes only the memory tables and does not interrupt live conversation streams. Each memory has a UUID, owner, project, category, topic, normalized and display text, sharing consent, direct-owner source, creation/update timestamps, optional expiry and version. Explicit owner input is the provenance; confidence is not inferred. The term index enables local exact-word lookup, retaining Bengali combining marks. The first updated server or CLI run rebuilds legacy terms without changing memory text or audit records; subsequent starts skip the rebuild. Index entries are replaced on correction and cascade on deletion. No retrieval cache or remote index exists. Audit records store operation, owner, count and timestamp, without text or identifiers of deleted memories. Timing logs contain elapsed time and result counts only.

Use a private terminal for management; search arguments and printed results may be visible to the local OS or terminal history. Secret checks reject credential indicators, common key formats, embedded credentials, and long opaque strings. No pattern filter can identify every arbitrary secret. Store only reviewed, non-secret facts. There is no document import path. Free-form chat text, tool output and model suggestions cannot write memory. A natural-language request to remember a fact must be confirmed through the local CLI.

To delete, first list or search the relevant scope, confirm the exact ID or category/project, and run the matching delete command. Logical deletion and term removal occur together with SQLite secure_delete enabled. Backups, filesystem snapshots, SQLite journals, any earlier model requests, and replies already stored in conversation history have separate retention. Removing the primary memory does not erase them; manage retained copies separately. No owner backups or chats were deleted in this milestone.

## Request assembly and limits

The engine looks up terms from the latest user message, separately from Phase 3 history selection. MY_AGENT names the my_agent scope; use @project:slug to select another project. Multiple different explicit project selectors suppress retrieval. With no project selection, only the personal scope is eligible. Scope, active expiry and sharing consent are mandatory filters. Rank eligible records by count of matching terms, then update time. A repeated exact history entry is suppressed. The default limit is three records and 1,200 Unicode characters of serialized memory data. Configure SORA_MEMORY_LIMIT (0–30) and SORA_MEMORY_CHARS (0–8,000); zero disables injection. The label and request envelope are additional overhead. Memory appears as labeled JSON in a user-role message, beneath the canonical system instruction. It cannot add privileged roles. Memory lookup makes no network call.

Exact-word matching is not semantic inference. A common matching word can produce a weak result; synonyms or non-English text can be missed. Topic uniqueness resolves labeled conflicts, not differently worded contradictory facts. OS ownership is the current authorization boundary; a multi-user service would require authenticated principals. Content detection, role separation and instructions mitigate exposure and prompt injection without guaranteeing model obedience.

## Performance and next step

An isolated synthetic database with 500 shareable project records was queried 200 times with the three-record, 1,200-character defaults. Local retrieval and serialization measured 3.707 ms median and 5.216 ms p95; the final block was 546 characters. This is a local microbenchmark, not a Gemini latency or cost result. Recommended Phase 5 evaluation: measure relevance, false matches, consent and deletion behavior on an owner-reviewed example set before broadening retrieval. No new provider, embedding API or production rollout is required for this test.

## Delivery verification

The complete backend suite passed 318 tests and 9 subtests in 46.67 seconds. One opt-in live Gemini test was skipped. Both frontend tests and the isolated Chrome regression suite passed at four viewport widths. The provider contract fixture observed one upstream request with a relevant consented memory, one system message, and the original user question. Telemetry matched the actual payload sizes. No live Gemini inference was used.

The migration was rehearsed on a restored copy of the owner database: all 7 chats, 18 messages and 18 events matched before and after, and SQLite integrity_check returned ok. The verified Git bundle and consistent SQLite backup are in work/phase4-backup in the workspace. No production migration, restart, deployment or push was performed.

Changed files: app/conversation/{engine,instructions,providers,store,memory,memory_cli}.py, tests/test_conversation_engine.py, tests/test_owner_memory.py, docs/PHASE4_MEMORY.md.
