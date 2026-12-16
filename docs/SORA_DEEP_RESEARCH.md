# Deep research

Start a normal authenticated SORA chat turn with `/research <question>`. For
example: `/research How do the approved calibration and maintenance procedures differ?`
Nothing changes for ordinary questions or `/kb`.

The reviewed Deep Research prompt profile guides both stages. Its synthetic examples illustrate uncertainty and conflicting evidence. The existing JSON contracts and budgets still apply.

SORA plans distinct search queries, retrieves and deduplicates excerpts, then
assembles findings by subquestion. Like `/kb`, the answer is extractive: it uses
source quotes SORA can check verbatim and shows the corresponding Knowledge
Base document and chunk or the Wikipedia article URL. Unsupported sections are marked as such. SORA verifies excerpt
provenance, not that a source is correct, current, or sufficient by itself.

Knowledge Base retrieval uses documents the owner marked as shared. To also
search the public English Wikipedia corpus, set `SORA_RESEARCH_WEB=1` in the
server process environment and restart SORA. This enables Wikipedia search for
both `/research` and the Deep research composer toggle. The free MediaWiki
Action API supplies plain-text article introductions. Coverage is limited to
English Wikipedia articles.

When enabled, SORA sends up to 240 characters of each research subquery to
Wikipedia. Keep sensitive questions in local-only research by leaving this
setting disabled. SORA excludes chat history, owner memory, skill references,
and Knowledge Base excerpts from Wikipedia requests. The configured model
provider receives the question and selected evidence. Both local and web
excerpts are treated as untrusted text.

Each step makes at most one HTTPS GET to the fixed Wikipedia API endpoint,
requesting up to two 1,200-character extracts. SORA caps each response at 32 KiB,
checks all resolved addresses before connecting directly to a validated
endpoint, validates TLS for the configured hostname, and rejects redirects.
Search results supply no request destinations. Unavailable web evidence leaves
the shared Knowledge Base available within the existing turn deadline. Web
excerpts use the same prompt budget and exact-quote validation as local sources.

The existing chat stream displays progress as short entries in the saved reply.
The usual Stop action can cancel any phase. The turn journal records phase names;
operational events and model usage use the existing turn IDs and diagnostics.
Progress and events do not include query strings or source text. An incomplete,
cancelled, or quota-limited run does not publish an unverified answer.

| Environment variable | Default | Accepted range |
| --- | ---: | ---: |
| `SORA_RESEARCH_WEB` | 0 (disabled) | 0–1 |
| `SORA_RESEARCH_MAX_STEPS` | 3 retrieval steps | 1–5 |
| `SORA_RESEARCH_MAX_OUTPUT_TOKENS` | 1536 requested output tokens across model calls | 768–4096 |
| `SORA_RESEARCH_MAX_INPUT_BYTES` | 24,000 serialized prompt bytes across model calls | 8,192–65,536 |
| `SORA_RESEARCH_TIMEOUT` | 45 seconds, capped by the normal provider timeout (usually 30 seconds) | 1–180 |

At most two provider calls are made (no automatic retries). Planning uses at
most 256 requested output tokens, taken out of the same budget; it is skipped
for a one-step run or when the prompt budget is too tight. Synthesis is skipped
when there is no eligible evidence. Input is bounded by bytes because the
backend has no provider-independent tokenizer. The per-call prompt limit and
existing knowledge limit still apply. The default provider remains Gemini.

## Offline resource profile

Research now measures its empty synthesis prompt once per turn, then budgets
each excerpt by its exact contribution to the nested UTF-8 JSON. It still
assembles and checks the final prompt before dispatch. This reuses only a
request-local byte count; no excerpt, retrieval result, model output, or
authorization decision is cached between turns.

Run `python -m scripts.research_resource_eval --samples 30` from the repository
root. To compare against the merged #63 baseline, use a separate worktree at
`a8179d0`, then run the same script from that worktree's root with
`PYTHONPATH=.` and the absolute path to this branch's
`scripts/research_resource_eval.py`. Use a fresh disposable database per run
as the script does. It uses synthetic English/Bengali material, a fixture
provider, and the real Engine and SQLite stores. No provider or research web
requests are sent.

| Workload | Median wall, before → after | Median CPU, before → after | Research prompt builds | Prompt bytes | SQLite statements | Fixture calls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Chat + Memory (control) | 5.81 → 5.66 ms | 4.97 → 5.17 ms | 0 | 3,313 | 41 | 1 |
| Grounded /kb (control) | 9.55 → 9.40 ms | 8.65 → 8.69 ms | 0 | 4,234 | 127 | 1 |
| Sparse research | 11.34 → 10.56 ms | 10.45 → 9.90 ms | 4 → 3 | 8,686 | 142 | 2 |
| Dense research | 38.01 → 28.33 ms | 37.12 → 27.78 ms | 32 → 3 | 23,715 | 642 | 2 |

Times are from 60 samples per variant, alternating the baseline and changed
research implementation in the same process; controls use identical paths.
Dense wall p95 fell from 59.21 to 42.65 ms. Separate worktree runs confirmed
the dense build-count and allocation improvements; sparse timing varied
between runs. Median traced peak Python allocation averaged about 187 → 177
KiB for dense research and stayed about 65 KiB for sparse research. Allocation
measurements are separate from timing and exclude SQLite native allocations
and process RSS. SQLite counts are trace callbacks, including transaction and
FTS work, not disk I/O. Static counts are unchanged unless shown with arrows.

Both variants selected the same ordered excerpts in the fixture (29 dense and
2 sparse); prompt bytes and fixture calls were unchanged. A byte-boundary
regression test covers quotes, backslashes, newlines, Bengali and emoji against
the complete wire prompt. This is a local processing improvement, not a
claim about production latency, provider tokens, or live answer quality.
Database and provider behavior remain unchanged; no cross-turn caching or
retrieval changes were needed.

## E4 evidence integrity

E4 fixes two failures reproduced on merged #98 (`e1609ba`). The Knowledge
Base returned both required passages for different subquestions, but research
packing used only document and chunk identity and discarded a later excerpt
from the same chunk. Also, a model could return one exact numeric quote as
supported even when a different local document already in the same prompt
gave a conflicting value.

Research preserves the original ranked, budgeted source rows and citation
IDs. A distinct local character span of an already selected chunk can be
added at the end if it fits the existing prompt budget. Exact spans still
deduplicate; the existing fixed-endpoint web path retains its first row per
article. Later spans cannot displace an earlier local or web row. No change
to M1 search, /kb packing, provider consent, scope, or freshness filters.

The research renderer reuses the /kb check for disagreements between whole,
untrimmed local paragraphs with matching English numeric statements and
units. If the model selects one such statement but omits a different value
from another selected document, SORA reports that it cannot verify a single
value. When both sides are cited, the published excerpts retain attribution.
Citations must preserve a numeric range or the sign of a standalone value;
for example, a source that says “−8 degrees” cannot support “8 degrees”
unless the positive value occurs separately. Matching local numeric facts
compare both ASCII and Unicode minus without changing the displayed quote.

Extract matching is not proof of truth or entailment. The numeric check is
not a general contradiction detector: it does not cover clipped paragraphs,
paraphrases, general unit conversion, web evidence or evidence not packed.
This change does not add cross-turn caching or freshness inference. It
preserves the same per-turn reuse, local replacement rules, untrusted-text
handling and approved input boundaries.

### Offline E4 evaluation

Use Python 3.12 and run from the candidate root:

```sh
python -m scripts.evaluate_research_evidence --samples 80 --assert-labels
```

For the baseline, run the same version of the script from a separate
worktree at `e1609baee8c9aaa4e9490b0d77d2b6f4f9c5a3f5` with
`PYTHONPATH=.` and the absolute path to the candidate script (omit
`--assert-labels`). The corpus has 2 development and 10 held-out labeled
synthetic cases with actual SQLite retrieval, production research packing
and rendering, and a scripted provider. Labels distinguish required facts,
attempted quotes and the expected outcome. Tests' worktrees and databases
must not point at installed owner state.

| Offline metric | Merged #98 | E4 |
| --- | ---: | ---: |
| Correct outcomes, overall (held-out) | 8/12 (8/10) | 12/12 (10/10) |
| Required facts retrieved from Knowledge Base | 17/17 | 17/17 |
| Required facts in packed context | 14/17 | 17/17 |
| Packed-row precision (contains a labeled fact) | 14/16 | 17/19 |
| Valid published citations | 10/10 | 12/12 |
| Unsupported published assertions in fixture | 1 | 0 |
| Mean packed evidence / total request bytes per case | 602 / 6,333 | 850 / 6,593 |
| Scripted model dispatches / actual provider calls per corpus | 15 / 0 | 15 / 0 |
| Local elapsed time, p50 / p95 | 0.826 / 2.184 ms | 0.824 / 2.398 ms |

Bytes are rounded UTF-8 lengths, not provider tokens. Times are medians of
three alternating runs per version, 80 repetitions and two warmups per case
per run, on Python 3.12.16 / SQLite 3.53.1. This is a recall-for-context
trade-off, not a demonstrated speedup. The valid-citation count checks
whether published text actually appeared in the cited packed row, not its
semantic accuracy; the omitted-conflict label separately catches a
misleading exact quote. The fixture exercises superseded-version exclusion,
private-text exclusion, repeated sources within a turn, a near-match
distractor, missing evidence, fabricated IDs/quotes and a synthetic
indirect instruction. It does not prove that real models ignore injections
or decompose questions well; it verifies publication of scripted outputs.
The existing M1 regression suites kept 9/9 ranking facts packed and 39/39
context-selection passages, with 6/6 correct abstentions.

### Implementation references

The links pin the reviewed source and its repository-level license. No
upstream code, content, model, test data or dependency is shipped.

| Primary source | What E4 used or deferred |
| --- | --- |
| [RAGChecker metrics](https://github.com/amazon-science/RAGChecker/blob/6091f08c00e676e87a970f2aeb4a23a484746348/ragchecker/metrics.py), [paper](https://arxiv.org/abs/2408.08067) (Apache-2.0) | Grade retrieval coverage, packed evidence and answer grounding separately. Use exact fixture labels instead of claim-extraction models. |
| [DSPy Evaluate](https://github.com/stanfordnlp/dspy/blob/a07a98fdbf7716196ee6bb23da0e17e42fbe3f68/dspy/evaluate/evaluate.py) (MIT) | Record per-example decisions alongside aggregates. No optimizer or LM judge. |
| [ColBERT scoring](https://github.com/stanford-futuredata/ColBERT/blob/cc4f3dc91c0b45d2d08c251d9d95178285c65f1c/colbert/modeling/colbert.py) (MIT) | Token-level late interaction is a distinct ranking technique; the measured loss was after retrieval, so no neural reranker or index. |
| [Haystack document recall evaluator](https://github.com/deepset-ai/haystack/blob/6d5abe000942c04d355fe6140358e67f24b9ff68/haystack/components/evaluators/document_recall.py) (Apache-2.0) | A single hit is not all required evidence. Count all independently labeled facts, including facts from the same document. |
| [LlamaIndex sentence-window parser](https://github.com/run-llama/llama_index/blob/abf5e30743f8c2c46fce69c9a935091e10423fb9/llama-index-core/llama_index/core/node_parser/text/sentence_window.py) (MIT) | Distinguish source identity from the selected text window. Reuse SORA offsets; do not introduce another parser. |
| [Deep Agents skills middleware](https://github.com/langchain-ai/deepagents/blob/985f0e0c9a267a5d7de584c08c2ec498aafedde4/libs/deepagents/deepagents/middleware/skills.py) (MIT) | Reuse the Project EVOLUTION progressive-disclosure principle: pass selected windows, not entire documents. |
| [GPT Researcher context manager](https://github.com/assafelovic/gpt-researcher/blob/38bfe6814ef48dd9b8787b5f851a3c18236848ef/gpt_researcher/skills/context_manager.py) (Apache-2.0) | Per-question context selection motivates tracking distinct windows through aggregation. No web-agent or vector compression adoption. |
| [Hermes session search](https://github.com/NousResearch/hermes-agent/blob/e032882f8a726c31a827ef0abf5ceb3f14b93f52/tools/session_search_tool.py) (MIT) | Reuse the Project EVOLUTION on-demand lookup principle, not session-history injection or cross-turn caching. |
| [Promptfoo assertion dispatch](https://github.com/promptfoo/promptfoo/blob/0e8c772a9af6783ae6b2210385a5035feffcd1c1/src/assertions/index.ts) (MIT) | Keep deterministic output checks separate from model-graded evaluations. Only fixture assertions are in scope. |

### Release-bound acceptance

Record the draft head and the reviewed archive digest. Run the existing
[offline browser gate](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
using Python 3.12, Node 24.22.3 and sandboxed Chromium. This binds the source
SHA, branch, archive, backend import and served UI hashes. The modified
asset must fail before login. The existing launcher does not score E4
research. To check E4 in the browser, use another disposable extraction and
synthetic owner with a local scripted provider and `SORA_RESEARCH_WEB=0`.
Seed only the labeled documents from `scripts/evaluate_research_evidence.py`,
then send the development cases via the Deep research composer (or
`/research`). Supply the labeled planner output and the scripted synthesis
response by matching exact excerpts to the supplied IDs. Verify streamed
progress, both same-chunk quotes with distinct character ranges, the omission
warning without a single asserted value, and no external calls. Do not run
this against the installed owner database or enable a live provider. Browser
acceptance is revision-bound; do not inherit a result from an earlier archive.

## Compact local Knowledge Base applicability

A literal in-chunk applicability notice (for example, “Applicability: staging
replicas only.”) stays in the packed source text. If the notice cannot fit
with the relevant evidence, the compact lookup abstains instead of silently
falling back to an unqualified row. Different stored editions under the same
filename retain their source identities even if their text matches. Edition
ranking does not prove applicability. This does not resolve unlabelled
conditions, notices in other chunks, or semantic disagreements, and does not
guarantee that a model quotes all supplied conditions.

A local answer must also cite the full recognized applicability paragraph
from the same packed citation. A separate literal excerpt can satisfy this
requirement; a different edition cannot. If the output omits the notice,
the answer withholds the selected value and asks which condition applies.
Signed ranges and signed standalone values still require exact quotation.
When cited local documents disagree on a matched numeric statement and only
one gives an explicit scope, keep both excerpts and report the missing
applicability. Do not treat an unspecified scope as universal or as a match
for a stated condition.

Local Python, JavaScript and TypeScript citations render validated source
excerpts as literal blocks, preserving line breaks and indentation. For
newly indexed code, the local index records the actual starting file line
of each contiguous chunk. The citation derives its range from the selected
quote, not from a provider-supplied number. It displays the digest of the
original file bytes, even when CRLF is normalized to LF for retrieval.
Python comments are indexed as code text, not Markdown headings.

If the quote appears more than once in the packed span, keep the chunk and
digest without guessing a line range. Older rows lack line provenance and
retain chunk-level attribution until explicitly replaced through the normal
approved indexing path. No automatic reindex, source read, share change or
file execution occurs on lookup. Chunk-relative character offsets are still
not file offsets. A source citation does not prove diagnosis or execution.

### Independent sections and bounded source windows

If synthesis returns a malformed, missing, or duplicate step, that slot
stays insufficient. A different valid step may still show its exact
citations. A duplicate is never resolved by choosing one reply; invalid
envelopes and wholly unsupported responses still abstain. All surviving
sections use the same citation, applicability and numeric-conflict checks.

For mapped code, packing prefers contiguous full available lines if they
fit the same byte budget without losing the original window's query hits.
The pack counts each line’s query matches once as the window moves,
advances source line coordinates, and retains the checksum.
For an overlong line or when a line-aligned window loses required hits,
the previous clipped-excerpt path remains available. A line-aligned
excerpt is not a parsed function, dependency graph, or whole-program audit.
