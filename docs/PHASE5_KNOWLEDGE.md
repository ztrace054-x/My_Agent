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

Phase 18 accepts UTF-8 TXT, Markdown, JSON, HTML, DOCX and text-layer PDF. JSON is validated and indexed as text. HTML extracts text and headings without evaluating scripts, following links or fetching assets. DOCX extracts document-body paragraphs and named heading styles without unpacking files to disk. PDF uses local Poppler `pdftotext` and Linux `prlimit` for bounded text extraction and page labels. PDF ingestion requires those executables. OCR, encrypted PDFs, and rich layout reconstruction are outside this path. Input and indexed text are each limited to 512 KB. DOCX XML is bounded to 2 MB and PDF to 100 pages.

Retrieval keeps SQLite BM25 and lexical coverage. The default offline semantic scorer embeds a small curated vocabulary of concepts and nearby words. It scores cosine similarity and uses a conservative semantic fallback when lexical coverage is insufficient. It uses no learned model, API, or download. A trusted local integration can inject an `Embedder` into `Knowledge` or `Memory` for dense or sparse vectors. No learned embedding provider ships with SORA. An unavailable or invalid adapter falls back to lexical results. Semantic evaluation is bounded to 256 recent eligible rows plus the existing lexical candidates for knowledge. Scores are similarity values, not calibrated probabilities.

`SORA_KNOWLEDGE_LIMIT` accepts 1–20 with a default of four, and evidence stays within 3,200 serialized characters. Set `SORA_SEMANTIC_MODE=off` for keyword-only retrieval or `SORA_SEMANTIC_MIN` to a cosine threshold greater than zero and at most one, default 0.75. Set `SORA_KNOWLEDGE_RERANK=1` to promote distinct sources among eligible matches. Memory uses lexical results first, then semantic matches within the existing owner, project, consent, expiry and context limits. The index schema and existing backups require no migration.

Results carry request-local K labels, document and chunk IDs, format, heading or PDF page label, retrieval method, optional similarity, and known URL/version. Paths stay local. The system message holds the evidence policy. Excerpts stay in a user-role data block. The renderer accepts only exact quotes with valid labels and emits a warning for conflicting simple numerical statements with matching subjects and units across distinct documents. This check does not establish which source applies or detect arbitrary contradictions. A query with no eligible evidence returns the existing local insufficient-evidence response.

Plain-text ingestion executes no document content. File size and credential-pattern checks reduce exposure. The filter cannot recognize every secret, so review content before approving it. Document sharing is a single-owner flag, enforced by the retrieval query. There are no multi-user ACLs or HTTP management endpoints. Deletion removes active chunks and matchable index entries. Old backups, SQLite index segments, journals, filesystem copies and prior provider requests can retain data. Secure deletion of every physical copy is outside this interface.

## Evaluation and follow-up

Run python -m scripts.evaluate_knowledge. The synthetic dataset has four documents and six queries, including a synonym-only query, an irrelevant query and an embedded instruction. One run yielded micro precision@3 of 4/6, recall@3 of 4/5 and top-1 hits of 4/5. The unrelated weather query returned nothing. Shared terms caused two extra results and the synonym-only query missed. Across 600 local searches, median latency was 1.011 ms and p95 was 2.765 ms. The sample recovery context was 461 characters. These measurements use synthetic SQLite fixtures. No owner documents were registered in the live database and no Gemini calls were made.

Phase 6 recommendation: evaluate a small owner-approved corpus with expected citations and near-miss queries. Validate model attribution and abstention in a bounded live evaluation before considering broader activation. Review conservative query expansion against the synonym misses.

## Final verification

The full backend suite passed 323 tests and 9 subtests in 39.13 seconds. One opt-in live test was skipped. Both frontend tests and browser regression checks at four widths passed. A restored copy migrated with all 7 chats, 18 messages and 18 events identical and SQLite integrity passing.

Changed files: app/conversation/{knowledge,knowledge_cli,memory_cli,store,engine,instructions,providers}.py, scripts/evaluate_knowledge.py, tests/{test_knowledge,test_conversation_engine}.py, and this report.


## Current retrieval and citation compression

Shared Knowledge Base context ranks exact terms and bounded local concept
matches together. Lexical coverage supplies the first ranking signal.
Document indexing time breaks ties within lexical retrieval, and optional
source diversity remains available. Scope and sharing checks run before
candidate scoring. Duplicate bodies are removed.

For provider context, a long indexed chunk can be represented by a
query-ranked contiguous excerpt of up to 720 UTF-8 bytes. The citation retains
the original document and chunk IDs, document version when available, indexing
time, and character offsets for compressed excerpts. Indexing time records
when SORA ingested the document. Check the source’s own publication date for
factual freshness. Quotes still have to match their supplied excerpts
verbatim. The shared evidence block enforces its serialized UTF-8 byte budget.

Grounded defensive skills can also cite exact-ID records from the opt-in
[public vulnerability cache](SORA_VULNERABILITY_INTELLIGENCE.md). Those
records retain public provenance and retrieval time and fall out of retrieval
when their snapshot expires. Public refresh remains an owner-run operation.

### Explicit companion definitions

For a compact `/kb parcelPrice rateBasis` request, SORA can add one
unambiguous, explicitly named declaration candidate from already shared,
line-mapped Python, JavaScript or TypeScript source. It uses the original
lexical search and appends the candidate only after the regular evidence
has been packed and only if the existing passage and byte budgets allow.
Filename language and stored edition must match; an unversioned match is
not proof that the files belong together. Source coordinates, original
line completeness, and digests stay bound to each document.

This recognizes narrow declaration shapes, not imports or program
dependencies. The evidence is labeled as an explicit name match with
unverified linkage. If it is missing or ambiguous, look up the exact
helper separately. Local search and general relevance thresholds do not
change; no new data is shared.

### Caller-only source lookup

Compact `/kb invoice` can add one static reference when one primary source
survives packing. The caller must directly return the result of a single
named call. A separate file requires an explicit relative import, the
exact indexed sibling path and a matching nonempty version supplied at
approved ingestion. Use `from .maths import twice` in Python or a named
import from `"./maths.js"` or `"./maths.ts"` with the matching suffix.
Aliases are supported. Both records must already be shared. Same-file
calls can use an upload. Separate uploads have no shared project binding.

Only complete ASCII modules of at most two intact indexed chunks are
considered. The Python subset uses the AST. JS and TS accept a small
whole-module grammar with single-line functions and explicit semicolons.
There is no loader, path discovery, recursion into imports or execution.
A matching source declaration cannot establish runtime module resolution.
Unsupported cases retain the ordinary evidence and carry an unresolved
notice when space permits. Naming both identifiers still requests the
separate explicit-name lookup. Missing evidence never authorizes guessing.

### Optional identity for separately uploaded code

After indexing a Python, JavaScript or TypeScript file, open its optional
source association in Knowledge Base. Assign a project ID, edition and exact
project-relative path. Related files must use the same chosen project ID and
edition. The path is an index label, never a filesystem location. Uploads are
unbound by default. Association edits require approval and the current revision;
duplicate identities are rejected. Deletion removes the association. An
association does not change sharing. Only currently shared indexed bytes can
provide a companion. Project, edition and path labels are not sent to models.
A static match is not proof of runtime resolution; unsupported syntax abstains.
