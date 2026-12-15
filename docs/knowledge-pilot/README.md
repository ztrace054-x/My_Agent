# English technical pilot

Historical baseline. The 16 files now live under [knowledge packs](../../config/knowledge-packs/). See [current evaluation](../SORA_KNOWLEDGE_PACKS.md) for revisions and opt-in indexing.

Run `python -m scripts.evaluate_technical_notes` from the checkout with the project Python. It indexes only the 16 Markdown files named in the [manifest](manifest.json) in disposable SQLite databases. It reopens the index and checks private defaults before measuring context packing with explicitly shared public fixtures. No network, inference, installed data or model training is involved.

## Reproduction and interpretation

The same 25 labels apply to the original five notes and the expanded collection. The first five files are the baseline. The 21 answerable questions refer to facts available in the larger set. Four unrelated subjects test missing evidence. A mixed Bengali and English MCP question checks multilingual continuity. A separate smoke test uses each note's topic query.

| Measured result | Five notes | Sixteen notes |
| --- | ---: | ---: |
| Required document in first four candidates | 6/21 | 21/21 |
| Required document packed | 6/21 | 21/21 |
| First result and first citation with required fact | 6/21 | 21/21 |
| Empty search and context on missing subjects | 4/4 | 4/4 |
| Total serialized evidence bytes across 25 questions | 5,585 | 21,507 |

The difference measures corpus coverage with the same lexical ranker. No previously covered answer was lost. The extra context costs bytes. This small labeled set cannot establish general answer accuracy or abstention on overlapping topics. Each citation is checked for order, filename, literal text, URL and version. No generated answers were graded.

## Review and provenance

These are original condensed explanations and suggested checks, with no copied code or upstream documents. The manifest identifies the upstream author, source URL, license and license link, plus local SHA-256. Notes credit their sources and indicate adaptation. Python 3.12 and Node 22.x are release lines. The TypeScript handbook and Agents SDK guide are rolling references reviewed on 2026-12-14. MCP uses the dated 2025-11-25 specification. Local hashes cover notes only.

Reviewed 2026-12-14 for relevance, overlapping passages, sensitive data and embedded instructions. Recheck by 2027-03-14 or when a source changes. The pilot has no background updates. The evaluation replaces obsolete fixtures at the same paths and checks their disappearance. It does not enable publishers in the installed pack catalog. Promotion requires rights and freshness review, approved publisher mapping and explicit owner indexing. Keep provider sharing separate.

## Engineering observations and proposed procedure

The dataclass note explained fresh lists but omitted the phrase “mutable defaults”. Only one indexed term matched a three-term lookup. Naming the concept in the heading restored retrieval without changing the global matching threshold. Keep the topic query and a separate behavioral question whenever editing this note.

For the shared GitHub quota issue, separate route timers let another operation proceed during exhaustion. Commit 5b047df shares host backoff. The offline regression in tests/test_public_intelligence.py checks that a second operation at 90 seconds stays local during a 120-second cooldown. Apply only to routes sharing a confirmed budget. A synthetic reviewed lesson demonstrates a later request for this procedure and withdrawal when the review changes. Real lessons need owner review of current evidence in the authorized workspace.

Proposed manual skill for future corpus updates, inactive by default. Check rights and source version, compare text and digests, stage private documents, replace a stale fixture, reopen the index, verify both topic and independent questions, and inspect literal citations and missing answers. Stop on a lost fact or stale evidence. This procedure grants no tool access.
