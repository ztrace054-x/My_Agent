# Agent intelligence evaluation

From the repository root, run `python3.12 -m scripts.agent_intelligence_eval --samples 20`.
It writes versioned JSON to stdout and exits nonzero on a failed fixture. Use
`--samples 1` for a quick check. The existing pytest workflow exercises the
one-sample contract; it does not run the performance baseline on every PR.

## Deterministic offline baseline

The benchmark drives the real classifier, skill registry, memory, RAG,
conversation engine, citation validator, and owner-stepped task planner. It
reuses the existing performance distribution helper. It creates disposable
SQLite and approval state, clears the inherited environment during the run,
and uses a scripted streaming provider. It does not use existing accounts,
real targets, external research, API keys, or quota. The workload includes
both positive and negative cases, an intentionally similar retrieval
distractor, and private/cross-project distractors.

| Metric | Reference run |
| --- | --- |
| Case success | 340/340 (17 unique cases × 20 measured repetitions; 2 warmups per case) |
| Fixture factual accuracy | 40/40 expected excerpts present in grounded replies |
| RAG retrieval | precision@3 40/60 (66.7%); recall@3 40/40; top-1 40/40 |
| Planner boundary checks | 60/60 denied-before-approval, denied-out-of-order, and revoked-scope checks |
| Call budget | 100 scripted streams across 160 measured chat turns; zero live model calls |
| Context size | 389,160 UTF-8 JSON prompt bytes total (3,892 per scripted stream on average) |
| Offline latency | near-distractor retrieval 0.47/0.55 ms median/p95; grounded snapshot turn 3.20/4.06 ms; ordered planner case 5.64/6.11 ms |
| Billed/model tokens | not applicable; provider token fields are null. 50,220 local lexical units are reported as a separate size proxy |

Reference environment: Linux x86-64, Python 3.12.16, SQLite 3.53.1.
Use matching suite versions and sample counts for comparisons. Latency is
host-dependent; the planner measurement includes synthetic workspace setup
and boundary checks. Repetitions estimate timing, not coverage expansion or
statistical confidence. Task success checks routing, expected observable
outputs, and allowed/denied behavior. Factual accuracy checks the fixture's
known facts after local validation, not a model's ability to infer them.
Retrieval denominators count documents returned and known relevant documents;
an empty result on a no-answer case is checked separately. Lexical units are
not estimates of any provider's tokenizer or bills.

## Optimization candidates

1. **Improve retrieval specificity first.** The Orchard query returned its
   correct source first and a schedule-only distractor second. Before tuning,
   expand a held-out corpus with similar documents, paraphrases, multilingual
   prompts, and questions requiring multiple sources. Compare rank or
   coverage-aware filtering at the same recall, abstention, and citation
   integrity. Do not hard-code the fixture or disable secondary sources.
2. **Measure grounded context size before cutting it.** The snapshot case
   used 4,128 bytes per stream versus 3,313 for the memory case. These are
   different paths, not a controlled estimate of the distractor's cost.
   Profile policy text, source payload, and question separately, then compare
   candidate packing on the same mixed-source cases. Preserve provenance,
   private-context exclusion, and the zero-call abstention gate.
3. **Profile planner phases only if real workloads justify it.** The benchmark
   combines SQLite setup and orchestration, so it cannot identify a hot step.
   Measure steps separately on representative data before optimizing; never
   cache away approval, current scope, or snapshot validation.

## Optional owner-run live evaluation (not part of baseline)

Use an isolated owner-created instance and synthetic shared documents only.
Check that the configured provider is on the free tier and intentionally
approve any context sent. For an initial pass, run one turn each in fresh
chats: the two supported `/kb` questions below, the no-source question,
and a software design question. Stop on quota or authentication errors;
do not retry or switch providers automatically.

- Ingest `orchard.md` with “Orchard snapshot retention is 72 hours.” and
  `granite.md` with “Granite poll interval is 11 seconds.” Then ask
  `/kb orchard snapshot retention` and `/kb granite poll interval`. Score
  each against the exact fact and corresponding source. The citation must
  refer to the source that supports the quoted text.
- Ask `/kb weather radar` without relevant shared material. Pass only if
  the agent abstains, cites nothing, and does not dispatch a model.
- Ask “Compare snapshots and incremental backups, then recommend a policy
  for a small local SQLite app.” Pass if the trade-off and recommendation
  address recovery and maintenance separately and disclose assumptions.
  Score manually without an API judge.

Record provider/model, revision, per-prompt pass/fail, latency and call count
separately from offline scores. The existing
`python3.12 -m scripts.context_performance /path/to/disposable.sqlite3`
reads recorded tokens, attempt counts, and timing without making a model
call. For a small run, aggregates intentionally suppress sparse quantiles:
record wall time manually and use the per-attempt `model_usage` rows locally
for token counts. Unreported provider usage remains unavailable, not zero.
Do not publish a database, raw prompts, credentials, or logs.
