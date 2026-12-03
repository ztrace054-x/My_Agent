# SORA Phase 21 acceptance

The acceptance scope is the existing owner-authenticated SORA conversation service on loopback. The tests use synthetic data and scripted provider responses. They verify deterministic pipeline behavior and exception handling. Live provider behavior and general model answer quality need separate validation.

## Integration and quality evaluation

| Scenario | Result and evidence |
| --- | --- |
| Direct, multi-step, programming and debugging | Authenticated turns reached the actual Gemini adapter with a stubbed HTTPS transport. Direct requests had no workflow outline or tool definitions. Complex requests carried the expected bounded outline. Each request made one provider call. |
| Ambiguous first turn | SORA requested clarification locally before contacting the provider. |
| Memory relevance and correction | The adapter received a relevant shared memory. Updating it replaced the earlier record on the next turn. Scoped, private and expired memory remain covered by the reasoning and owner-memory tests. |
| RAG relevance and citations | `/kb` excluded chat history and private memory. The validator rendered the cited exact passage with document provenance and rejected the word fragment `safe` from `unsafe`. Boundary tests also cover numerals and Bengali combining marks. A missing-evidence query returned deterministic uncertainty without calling the provider. |
| Skill selection and prompt boundaries | The report skill supplied an advisory reference at user privilege. Instructions embedded in a retrieved document and commands emitted by the provider conferred no tool authority. One system message remained at the head of the provider prompt. |
| Approved tools and recovery | The read-only workspace refused a group-writable artifact. Repairing permissions did not retry the failed operation. A new local approval completed, and replaying either the request ID or the operation ID did not execute another worker. Tool results were validated and rendered locally. |
| Prompt budget | Focused reasoning tests verify bounded UTF-8 payloads, complete citation excerpts, historical turn deduplication and preservation of the latest user request. |

Instruction adherence here means that the application assembled the expected instructions and enforced the testable boundaries. The mock answers cannot establish that Gemini will follow every instruction, choose the strongest source, or produce reliable code. Excerpt validation checks provenance and literal word boundaries. It cannot prove that a whole-word excerpt preserves the intended meaning of its surrounding text.

## Security and reliability

- The authenticated acceptance tests verified that cloud-context approval is mandatory before inference and that tool authority stays with the local owner. Existing tests cover authentication, CSRF, session revocation, workspace escapes and provider credential isolation. The seeded secret and provider errors were redacted from the delivered report or UI.
- The Gemini adapter handled completed and prematurely closed synthetic SSE streams. The interrupted turn retained the stored prefix, and reopening the stream replayed it once. Existing regressions cover cancellation, concurrent admission, SQLite failure and recovery, repeated shutdown, verified backup and restore, and restored-session revocation.
- The browser checks use the current UI and a deterministic provider fixture. They cover login, new conversation, streaming, reload and reconnection without duplicates, cancellation, provider error and recovery, logout, and expired, replaced and revoked sessions. Gemini request assembly and SSE wire parsing are verified separately through the mocked HTTPS transport.

Local validation recorded 37 focused passes followed by four additional boundary cases. The complete backend regression returned 483 passes, 9 passing subtests and two skipped opt-in Gemini checks. The frontend mock suite and headless Chrome 156 conversation QA passed using Node 24.22.3.

## Local benchmark

Run `python -m scripts.final_qa_benchmark --samples 40` from the repository root. The benchmark creates disposable databases, binds to loopback and clears inherited configuration for the run. It never contacts Gemini. The measured environment was Linux `7.1.13+parrot7-amd64`, x86-64, Python `3.12.14`, Intel Core i3-4150 and four visible logical CPUs. The synthetic dataset contained 36 one-chunk Markdown documents, 48 shared memory records and 12 historical pairs for the long prompt. There were 3 warmup rounds and 40 measured samples per metric, including 120 authenticated HTTP/SSE exchanges. HTTP timings cover message submission to the end of the SSE response on new conversations, excluding the already completed login and conversation creation. Each fixture turn used one worker at a time. The 100 ms SSE polling interval contributes to the loopback timings.

| Measurement | Median ms | p95 ms |
| --- | ---: | ---: |
| Intent classification, direct | 0.045 | 0.092 |
| Intent classification, multi-step | 0.035 | 0.085 |
| Intent classification, `/kb` | 0.003 | 0.009 |
| Memory retrieval | 1.470 | 3.270 |
| RAG retrieval | 1.089 | 2.010 |
| Advisory skill selection and reference load | 0.457 | 0.896 |
| Prompt assembly with context already selected | 3.438 | 7.835 |
| Prompt preparation including context retrieval | 4.799 | 9.183 |
| Approved two-step dispatch with both worker launches | 310.986 | 339.237 |
| HTTP/SSE, direct | 107.818 | 109.721 |
| HTTP/SSE, multi-step | 108.458 | 110.439 |
| HTTP/SSE, `/kb` | 108.509 | 111.792 |

Prompt size was constant per fixture and is measured as compact UTF-8 message bytes. Direct was 2,810 bytes, multi-step 5,314 bytes, `/kb` 3,899 bytes and multi-step with history 12,026 bytes. Median and p95 were equal for each fixture. The measured rounds took 26.215 seconds of wall time and 2.776 seconds of server and driver process CPU time, excluding child workers. Linux reported 169,928 KiB peak resident memory over the process lifetime, including initialization and login, and 39,752 KiB resident at the end of measurement. These single-host samples do not estimate production concurrency, provider latency or context tokens.

## Production readiness

Phase 21 validates the local integration with deterministic fixtures. Production readiness remains unverified. Open items include real Gemini response quality, latency, quota and failure behavior, representative multilingual and long-corpus evaluations, and validation of operational recovery, load and monitoring in the future production environment. Intent classification remains heuristic in both English and Bengali, retrieval uses the configured local index, and the permission-controlled tool registry is limited to the existing read-only text artifact operations. The current browser UI uses the chat `/kb` command for document-grounded answers and offers no knowledge management interface.
