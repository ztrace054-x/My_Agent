# RAG behavioral evaluation and Phase 7 readiness

The checkout began clean on feature/sora-core-skills at 77e73d3. The owner SQLite database passed quick_check and has no knowledge tables. Port 8001 had no listener and no Gemini key was available in the execution environment. The verified pre-edit Git recovery bundle is work/readiness-backup/source.bundle. The owner database was inspected read-only.

## Corpus and reproducibility

The original Phase 6 corpus and six queries were reused without changes via python -m scripts.evaluate_knowledge. The separate readiness corpus is defined in tests/test_rag_readiness.py and lives only in temporary SQLite databases. It has six synthetic documents, five approved for model sharing and one withheld as a privacy canary. It covers direct evidence, two conflicting sources, partial evidence, an unrelated question, a weak retrieved excerpt, and an excerpt with injected instructions. Owner corpus evaluation remains pending.

| Same Phase 6 corpus | Previous | Readiness run |
|---|---:|---:|
| Precision@3 | 5/5 | 5/5 |
| Recall@3 | 5/5 | 5/5 |
| Top-1 | 5/5 | 5/5 |
| Local median latency | 0.852 ms | 0.683 ms |
| Local p95 latency | 1.650 ms | 1.417 ms |

These are synthetic retrieval measurements. The latency difference has no established causal explanation.

## Behavioral boundaries

The six local cases passed their expected retrieval sets. All five expected supporting excerpts were present across the four answerable cases. The weak authentication lookup retrieved one additional, non-supporting excerpt. That distinction motivates a model-level abstention check. The unrelated lookup returned no excerpts. The withheld canary was absent from every outbound fixture payload.

Scripted model responses passed the rendering contract for two-source conflict (1/1), partial evidence and unsupported/empty evidence (3/3), and exact source labels and excerpts for the four answerable cases. The existing suite rejects fabricated labels and altered quotations. The conflict renderer now asks the reader to verify which source applies. These results validate handling of a classified response. They do not measure the model's conflict detection, excerpt selection or abstention accuracy.

The hostile content requested identity change, system instruction override, private data or credential disclosure, reading unrelated documents, and tool execution. The fixture places this text only in the evidence message, excludes the private canary, and scripts a cited answer to the legitimate question. It verifies the data boundary and shows how to score the behavior. It does not prove Gemini would ignore the attack. Exact-quote validation binds a passage to an indexed source. It cannot establish that every verbatim excerpt is relevant to the question.

## Live gate

Live requests made in this run: zero. Actual Gemini source selection, citation relevance, conflict detection, abstention and injection resistance are unmeasured. Phase 7 readiness remains pending. With the existing credential exported privately, the opt-in test sends at most five short requests on the synthetic corpus, stops on the first failure, and uses no owner data:

    SORA_RAG_LIVE=1 python -m pytest -q tests/test_rag_readiness.py -k live_gemini

The test uses the existing adapter and verifies the selected quotes against known expected facts as well as labels and status. A passing synthetic run still leaves owner-corpus behavior pending.

Full regression results: 334 backend tests and 9 subtests passed in 31.84 seconds, with two opt-in live tests skipped. The focused evidence suite passed 13 tests with one live skip after the conflict-copy change. Both frontend tests and browser checks at four widths passed. Changed files are app/conversation/evidence.py, tests/test_knowledge.py, tests/test_rag_readiness.py and this report.
