# Phase 5 knowledge base

## Phase 4 acceptance

The checkout started clean on feature/sora-core-skills at 4a19c50. The existing database backup passed SQLite integrity verification, and a fresh consistent SQLite backup and verified Git bundle are in work/phase5-backup. On a restored copy, the actual owner CLI created, searched and deleted a personal record with share=0. The existing 318-test backend suite passed with 9 subtests and one skipped optional live test. It covers consent, scoped retrieval, deletion and the owner-to-provider request boundary. Port 8001 had no listener. Updated servers were exercised on disposable SQLite files during tests. The owner database and service were left out of rollout.

## Owner workflow

Run these commands from the checkout. The knowledge CLI uses the current OS account, an owner-only existing project database, and its existing SQLite transaction rules. The source path is the registered identity. Replace a document at that same path to retain its ID. Files are read only on explicit ingestion.

    python -m app.conversation.knowledge_cli ingest docs/PHASE4_MEMORY.md --approve
    python -m app.conversation.knowledge_cli ingest docs/PHASE4_MEMORY.md --approve --replace --share-with-model --version phase4
    python -m app.conversation.knowledge_cli list
    python -m app.conversation.knowledge_cli search "memory expiration" --limit 4
    python -m app.conversation.knowledge_cli delete DOCUMENT_ID --approve

Use /kb followed by the question in the existing chat composer. The normal cloud-context consent still applies. Only documents approved for model sharing are eligible for chat. Search can also be restricted to a document ID in the local CLI. The app does not automatically ingest approved paths, refresh sources or fetch URLs. An optional public source URL is attribution metadata.

## Storage, retrieval and trust

Three additive SQLite objects hold document metadata, chunks and an external-content FTS5 index. Triggers keep index rows aligned with chunks. Replacement and deletion are transactional. A raw SHA-256 hash rejects duplicate file bytes across sources. Chunk boundaries follow Markdown headings and bounded text spans. The document records preserve filename, exact local source path, optional URL and version, digest, sharing flag and update time. Local paths are excluded from the provider payload. Knowledge never writes to the separate owner memory tables.

The baseline accepts UTF-8 TXT, Markdown and JSON. JSON is syntax checked and indexed as text. PDF, HTML and DOCX are deferred. The host has a PDF extractor, but no PDF parsing isolation or page extraction was validated. No local embedding model was available in the inspected environment. Retrieval uses quoted lexical terms, SQLite BM25, an opt-in command and a bound of four results by default. SORA_KNOWLEDGE_LIMIT accepts 1–20. The serialized context is capped at 3,200 characters. Retrieval runs locally without another inference request.

Results carry request-local K labels, document name, section when available, chunk ordinal and optional URL/version. The model receives a separate user-role block of untrusted evidence. It is asked to cite only supplied labels, separate inference and general knowledge, and say when evidence falls short. An empty result sends an empty evidence list. The canonical core remains the only system instruction. Role separation and fixture tests verify assembly, while model citation accuracy and resistance to adversarial content require behavioral evaluation.

Plain-text ingestion executes no document content. File size and credential-pattern checks reduce exposure. The filter cannot recognize every secret, so review content before approving it. Document sharing is a single-owner flag, enforced by the retrieval query. There are no multi-user ACLs or HTTP management endpoints. Deletion removes active chunks and matchable index entries. Old backups, SQLite index segments, journals, filesystem copies and prior provider requests can retain data. Secure deletion of every physical copy is outside this interface.

## Evaluation and follow-up

Run python -m scripts.evaluate_knowledge. The synthetic dataset has four documents and six queries, including a synonym-only query, an irrelevant query and an embedded instruction. One run yielded micro precision@3 of 4/6, recall@3 of 4/5 and top-1 hits of 4/5. The unrelated weather query returned nothing. Shared terms caused two extra results and the synonym-only query missed. Across 600 local searches, median latency was 1.011 ms and p95 was 2.765 ms. The sample recovery context was 461 characters. These measurements use synthetic SQLite fixtures. No owner documents were registered in the live database and no Gemini calls were made.

Phase 6 recommendation: evaluate a small owner-approved corpus with expected citations and near-miss queries. Validate model attribution and abstention in a bounded live evaluation before considering broader activation. Review conservative query expansion against the synonym misses.

## Final verification

The full backend suite passed 323 tests and 9 subtests in 39.13 seconds. One opt-in live test was skipped. Both frontend tests and browser regression checks at four widths passed. A restored copy migrated with all 7 chats, 18 messages and 18 events identical and SQLite integrity passing.

Changed files: app/conversation/{knowledge,knowledge_cli,memory_cli,store,engine,instructions,providers}.py, scripts/evaluate_knowledge.py, tests/{test_knowledge,test_conversation_engine}.py, and this report.
