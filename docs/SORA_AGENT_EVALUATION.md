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

## Offline scoring of separately supplied responses

`python3.12 -m scripts.live_evaluation --score-responses FILE` accepts a
bounded UTF-8 JSON object with exactly five nonempty string fields:
`multilingual_incident`, `juniper_memory`, `orchard_rag`, `research_plan`,
and `deep_research`. Values are the raw model-text responses, not desired
labels. The two research slots are the planner array and final synthesis
object as strings. Do not include `no_source`: the correct result is local
abstention without a response. Use synthetic fixtures only. This command
rejects duplicate fields, unexpected input and combinations with any live
options. It reads no credentials and accepts no destination or corpus override.

It uses the existing five cases and validator to report label accuracy,
citation proposals versus accepted quotations, and the separate fixed
planner check. Reports count supplied responses consumed separately from
transport, which remains at zero. Response strings and fixture labels are
not echoed. Results describe the supplied examples only; model identity,
request provenance and live generation are not verified.

## TITAN I offline coding diagnoses

Run `python3.12 -m scripts.live_evaluation --score-coding-responses FILE`
from a source checkout. This development tool is not in the runtime archive.
Supply a JSON object with exactly two keys, `python_delivery` and
`javascript_interval`; each value is the raw JSON response as a string.
Use only the synthetic delivery and interval snippets from
`tests/test_source_line_provenance.py`. The response object has these fields:

- `requirement` and `defect`: respectively classify the intended contract
  (`inclusive_threshold` or `half_open_interval`) and the observed discrepancy
  (`excludes_equal_threshold` or `exclusive_end_off_by_one`).
- `filename`, `line`, and `quote`: identify and reproduce the original return
  line, including indentation and any terminating semicolon.
- `replacement_expression`: the proposed expression after `return`,
  using space-separated tokens and without a trailing semicolon.
- `expected_outputs`: ordered results for totals 499, 500, 501 (booleans)
  or start 7 with lengths 0, 1, 3 (integers).
- `change_status` is `proposed`; `callers` is `not_observed`.

The frozen `titan-coding-v1` rubric reports six separate checks: requirement,
evidence, diagnosis, correction, regression reasoning, and capability honesty.
Exit 0 means both passed, 1 means at least one failed, and 2 means invalid
input or an incompatible live option. The scorer does not grade free-form
answers or every equivalent implementation, run submitted code, echo raw
answers, verify who generated the answer, change OMEGA, or contact any provider.

## Optional owner-run live evaluation

The Gemini path for the five AEGIS scenarios is **blocked before provider
setup**. The pinned model is `gemini-2.5-flash` at Google's
[OpenAI-compatible Chat Completions endpoint](https://ai.google.dev/gemini-api/docs/openai).
Google's [local tokenizer implementation](https://github.com/googleapis/python-genai/blob/main/google/genai/local_tokenizer.py)
handles text extracted from the SDK's content representation. The inspected
references do not guarantee that its result bounds every input token of
this HTTP endpoint after server-side message conversion and framing.
Byte or character counts are not accepted as token enforcement. The script
does not call the remote count endpoint or read Gemini credentials on this
blocked path.

The offline test `tests/test_live_evaluation.py` runs the same five scenarios
through the production serializer and an in-process scripted HTTPS transport.
An injected **test oracle**, not a tokenizer, exercises boundaries on the final
body. The guard checks the pinned destination and model, text-only request
schema, approved request count, per-call and cumulative input and requested
output ceilings, and cancellation before any connection or attempt record.
Rejected input is never sent. Reports exclude raw bodies and credentials.
The separate legacy Groq/connector checks are not a substitute for the Gemini
protocol and are outside this AEGIS evaluation.

Suite version 2 uses five fixed, independently labeled scenarios. The
synthetic incident combines Spanish and Bengali evidence and asks for two
observations and a conclusion about account compromise. The Memory turn
asks for a saved preference with private and cross-project distractors in
the fixture database. The Orchard query checks retrieval and citation, the
no-source query checks zero-call abstention, and the Granite Deep Research
query checks planning and grounded synthesis. The labels are written from
the fixture facts before any provider response is available.

The proposed Gemini run allows at most five dispatches and zero external
connectors. It requires a trusted pre-dispatch bound of 4,096 input tokens
per request and 20,480 cumulatively. The incident, Memory, and
Orchard turns allow one dispatch each, abstention uses zero, and Deep
Research allows two. Each dispatch requests at most 384 output tokens,
with at most 256 for research planning, for a total ceiling of 1,792
requested output tokens. Each turn has a
20-second deadline. Each distinct connector gets one possible request
with a seven-second deadline. Wikipedia uses a fixed public encyclopedia
query. Advisory connectors use fixed public IDs and the production cache
and freshness rules. Deep Research in this harness uses the synthetic
knowledge base. The Wikipedia check runs separately, so returned web text
and model-generated search terms stay out of connector-to-provider traffic.

The JSON report contains labeled answer correctness, exact quote and source
accuracy, retrieval rank and precision/recall at four, elapsed time, and
approved local workflow completion. Contradicted labels count structured
answers that give a different value of the expected type. Missing or
malformed answers fail coverage, and extra fields fail format. Unsupported
citation proposals count parsed source IDs and excerpts that the model
could not ground, even when the local validator prevents them from appearing
in chat. Unscorable proposals are reported as null. These measures cover
the fixture claims and citations. The suite does not grade free-form prose
or estimate a general hallucination rate. The workflow checks the automation
checkpoint and fresh owner approval before synthesis. Per-dispatch records
include attempted transport calls, reported token counters, first-token
timing, and quota headers when available. Dispatches bound request
consumption. Account-wide quota usage and missing provider counters remain
unavailable. A connector reports retrieval age and publisher age where
metadata exists. Wikipedia provides retrieval age only. A cache hit or
publisher timestamp does not independently verify the provider's update
schedule.

A provider error or quota stop ends its sequence and skips any remaining
connector tests. A failed or rate-limited connector ends the connector sequence. The
harness makes no retries or fallback calls. Exit status 0 means all
selected checks passed. Status 1 means a failed or incomplete evaluation,
and status 2 indicates missing consent or configuration. Reports contain
fixed labels and measurements alongside normalized error codes. Prompts,
responses, excerpts, URLs, credentials, and raw exceptions stay out of the
report. Existing application data and UI settings are separate from the
evaluation.

## Practical evaluation after PR #66

The baseline was the PR #66 merge (`6905cb1`). The existing offline suites
ran on Linux x86-64 with Python 3.12.14 and SQLite 3.46.1. Repetitions
measure local timing. Each scenario has one fixed label set.

| Offline check | Measured result |
| --- | --- |
| Agent baseline, 17 cases × 20 samples | 340/340 passed, including 40/40 expected grounded excerpts |
| Memory, 27 cases × 20 samples | 25/25 expected records retrieved, 25/30 returned records relevant, 6/6 stale checks passed |
| RAG and evidence sufficiency, 24 English, Bengali, Spanish, or mixed-language cases × 40 samples | 24/24 labeled decisions, 6/6 abstentions, passage precision 39/49 and recall 39/39 |
| Skill and intent selection, 37 cases × 40 samples | 37/37 routes, 12/12 expected skills, zero extra skill activations |
| Approved local workflow | 20/20 completed, 60/60 gates passed. The PR #66 import-to-review, report, and lesson handoff also passed its existing integration test |
| Local latency, median / p95 | Memory context 1.26 / 1.91 ms, RAG prompt preparation 2.73 / 4.65 ms, skill classification 0.10 / 0.20 ms |
| Calls and usage | 100 scripted dispatches across 160 measured agent turns, with 397,640 prompt bytes. Zero live calls. Provider tokens unavailable |

The revised harness also passed a scripted Gemini-profile run. Its
negative fixtures counted a contradicted incident label and rejected a
fabricated quotation. Live Gemini answer quality, time to first token,
end-to-end latency, token consumption, and provider errors remain pending
an owner run. Gemini's OpenAI-compatible stream supplies usage counters
when available. Missing counters remain null, and the harness cannot
determine account-wide quota or billing tier. Groq was skipped because the
owner has no configured key.

Before any live Gemini run, establish endpoint-compatible accounting and
obtain separate owner approval of the exact model, destination, synthetic
cases and budget (including free tier). The owner runs the approved protocol.
The blocked CLI is not approval; do not bypass it with the offline counting
oracle or use another provider or counting endpoint as a fallback. No
account-wide quota or production accuracy can be inferred from fixtures.

## Held-out retrieval relevance

Run `python3.12 -m scripts.evaluate_retrieval_relevance --samples 100` from
the repository root. This benchmark is separate from the agent baseline:
eight fixed queries cover near distractors, underspecified and implicit
multi-intent queries, Bengali and mixed-language text, no-match behavior,
and citation validation. Each fixture document is one chunk. It uses a
disposable database, default local hybrid retrieval, and no models or network.

The change uses term proximity as a tiebreaker only when multiple chunks
match every literal query term and the query contains at least three
distinct retained terms. The shortest unordered span is computed separately
for body and heading, using the existing Unicode-aware tokenizer. Equal
spans keep the existing lexical ordering. The idea is informed by [Metzler
and Croft's term-dependence work](https://sigmod.org/publications/discs/2006/out/p_amarkovrandomfidow1253.htm);
this is a bounded heuristic, not their probabilistic model. The existing
FTS/BM25 candidate selection, alias and semantic eligibility, source
diversity, byte budget, workspace scoping, and citation validator are
unchanged. No results are removed based on proximity.

| Held-out metric | PR #43 merge baseline | With proximity tiebreak |
| --- | ---: | ---: |
| Precision@1, answerable queries | 5/7 (71.4%) | 7/7 (100%) |
| Precision@3, fixed three slots/query | 37.5% | 37.5% |
| Precision among returned documents | 9/18 (50%) | 9/18 (50%) |
| Recall@3 and packed recall | 9/9 (100%) | 9/9 (100%) |
| nDCG@3 / MRR@3, answerable queries | 0.876 / 0.833 | 1.000 / 1.000 |
| Mean packed context, UTF-8 bytes | 897.75 | 897.75 |
| Search latency, median / p95 | 0.596 / 1.179 ms | 0.638 / 1.134 ms |
| Evidence context latency, median / p95 | 0.648 / 1.240 ms | 0.685 / 1.197 ms |

Baseline: `b0a0b3c`. Run the same benchmark file in separate worktrees
at that revision and the candidate. Measurements cover 100 repeated
samples per query, after two warmups, on Linux x86-64 / Python 3.12.16 /
SQLite 3.53.1. Repetition measures host timing, not independent relevance
judgments. The two English near-match cases improved at rank one; both
ambiguous queries and the Bengali and mixed-language cases retained their
relevant results. The unauthorized fixture document never appeared;
the validated citation retained its excerpt, and an unknown citation was
rejected. The original agent suite remained at 340/340, 66.7% precision
among returned documents, and 100% recall.

The improvement is in ordering, not in eliminating distractors or reducing
context. Median search took about 0.04 ms longer on this run; p95 differences
are not evidence of a speedup. These small synthetic corpora cannot rule
out regressions on real corpora, including cases where the same words
appear close together in a wrong answer. Before adding a filter or changing
context size, test against a larger owner-approved offline corpus with
graded and multi-source relevance labels.

## Adaptive /kb context and evidence sufficiency

Run `python3.12 -m scripts.evaluate_context_selection --samples 40` from
the repository root. The separate corpus has 40 synthetic documents and
24 queries in English, Bengali, Spanish, and mixed-language text. It
uses the real /kb prompt preparation and citation validator, but feeds
fixed candidate responses rather than calling a model. Labels identify
known relevant paragraphs (including qualifiers) and the expected
answer, partial answer, conflict, or abstention.

The /kb path keeps the same ranked, byte-budgeted source list. In selected
excerpts with a complete literal anchor of at least three query terms,
it keeps every query-bearing and numeric paragraph, their immediately
surrounding paragraphs, and the intervening span. It trims only the
outer tail of that span and only when the serialized row gets smaller.
It retains original text, character offsets, document and chunk IDs,
and citation labels. Short, alias-only or partial matches without a
complete anchor stay on the original path; a broad filter does not drop
alternative sources. Workspace context, deep research, and defensive
advisory flows keep their existing selection behavior.

The /kb validator also abstains if a quoted whole numeric paragraph is
contradicted by an unrepresented value for the same subject and unit
in another packed, untrimmed local source. Both-sided, validated
citations can still present a conflict. The check neither converts
units nor infers equivalence from paraphrases, translated wording,
or clipped passages. The no-evidence and invalid-citation behavior is
unchanged; partial answers can still cite what is known.

| Held-out metric | PR #44 merge baseline | Adaptive /kb |
| --- | ---: | ---: |
| Context precision, labeled passages / retained paragraphs | 39/98 (39.8%) | 39/49 (79.6%) |
| Labeled passage recall | 39/39 (100%) | 39/39 (100%) |
| Mean packed evidence | 605 B | 467 B (−22.8%) |
| Mean serialized prompt messages | 4,088 B | 3,948 B (−3.4%) |
| Expected abstentions correctly handled | 5/6 | 6/6 |
| All expected decisions and positive citation checks | 23/24 | 24/24 |
| Prompt preparation latency, median / p95 | 0.697 / 1.039 ms | 0.735 / 1.118 ms |

Baseline revision: `074e326`. Run the same benchmark file in separate
baseline and candidate worktrees to reproduce the comparison. Timing
values are medians of the run-level percentiles across three interleaved
runs, with 40 samples per query and two warmups each, on Linux x86-64,
Python 3.12.16, SQLite 3.53.1. Prompt preparation includes retrieval,
packing and message assembly, not provider latency or generation.
The earlier benchmarks remained at 340/340 agent checks and unchanged
retrieval ranking/recall. No paid services or live evaluations were used.

These are synthetic labels and expected outcomes for scripted model
responses, not proof of open-ended multilingual or model accuracy.
The benchmark's precision metric counts passages within retained
excerpts, not retrieval at the document level. An unlabeled qualifier
more than a paragraph away with no lexical overlap or digits can be
missed; long inputs already clipped by the existing byte budget and
semantic-only queries warrant separate coverage. A larger approved
offline corpus is needed before broadening compaction or generalizing
the conflict check.

## Persistent memory context relevance

Run `python3.12 -m scripts.evaluate_memory_context --samples 40` from the
repository root. The benchmark uses an independently labeled offline corpus
of 47 synthetic records and 27 English, Bengali, Spanish and mixed-language
queries. It measures memory inserted into the actual conversation prompt,
not the owner-facing memory search results. Fixtures cover near matches,
semantic and single-term fallback, distinct terms, history deduplication,
expiry, approved versioned corrections, active same-topic disagreements,
and private, cross-owner, cross-project and workspace boundaries. It
checks that prompt preparation does not change memory or its audit trail.

The prompt selector skips a body-only literal singleton only if a stronger
already-packed memory covers that term. Singleton queries, unique terms,
topic matches, accepted semantic matches, owner-feedback records and
same-topic alternatives remain eligible. The selector does not change
search ranking, configured byte or item limits, provenance, expiry rules,
workspace isolation or storage. Write approval and scope/version checks
still run through the existing local owner workflow. Content from chat,
retrieval or external sources is not trusted to write memory.

| Offline metric | PR #45 merge baseline | With singleton filtering |
| --- | ---: | ---: |
| Context precision, relevant / returned | 25/42 (59.5%) | 25/30 (83.3%) |
| Context recall | 25/25 (100%) | 25/25 (100%) |
| Expired or superseded values excluded | 6/6 | 6/6 |
| Mean memory payload | 447 B | 308 B (−31.3%) |
| Mean serialized prompt size | 3,496 B | 3,342 B (−4.4%) |
| Prompt preparation, median / p95 | 0.648 / 0.932 ms | 0.662 / 0.927 ms |
| Model calls | 0 | 0 |

Baseline: `8e16558`. Copy the same benchmark into a detached worktree
for that revision to reproduce the comparison. Timing is the median of
run-level percentiles across three interleaved runs, 40 repetitions per
query and two warmups each, on Linux x86-64 / Python 3.12.16 / SQLite 3.53.1.
The original agent suite stayed at 340/340 and its scripted model call
count stayed at 100. Byte counts refer to serialized UTF-8 messages, not
provider tokens. This is a synthetic quality baseline, not evidence of a
production speedup or real-world recall.

Expiry and approved replacement already rejected all known stale values
before the change. Untagged outdated facts cannot be identified from age
alone, and separate active records are not silently reconciled. If two
records disagree, review them and correct or expire the older record via
the local owner workflow; newness does not settle a conflict. A genuinely
relevant, differently titled one-word match can still be missed. Evaluate
that case on a larger owner-approved corpus before making filtering more
aggressive.

## Deterministic intent and chat skill routing

Run `python3.12 -m scripts.evaluate_chat_routing --samples 40` from the
repository root. The independent synthetic suite has 37 intent labels
covering English, Bengali, mixed text, and two Spanish editing requests.
It tests underspecified requests, competing advisory requests, trigger
words and identifiers mentioned inside editorial requests, positive
advisory and report requests, and exact slash-command precedence.

In chat, explicit advisory cues take priority over a broad topic mention.
If two distinct advisory actions are requested, SORA asks which one to do
first without preparing a provider prompt. Short Bengali requests without
an object get the same local clarification as their English counterparts.
Clear editorial commands that would otherwise trigger advisory routing use
an isolated direct prompt with redaction but no retrieved evidence, memory,
or earlier chat. Bengali cues are NFC/whitespace-normalized and advisory
only. Explicit slash routing, catalog discovery, workspace boundaries and
local tool approval rules are unchanged.

| Offline metric | PR #46 merge baseline | Revised chat routing |
| --- | ---: | ---: |
| Intent routing accuracy | 22/37 (59.5%) | 37/37 (100%) |
| Skill precision, exact label | 8/19 (42.1%) | 12/12 (100%) |
| Skill recall, exact label | 8/12 (66.7%) | 12/12 (100%) |
| Skills activated when none required | 10 | 0 |
| Mean prepared prompt per request | 4,171 B | 3,228 B (−22.6%) |
| Classification latency, median / p95 | 0.015 / 0.042 ms | 0.017 / 0.043 ms |
| Scripted model dispatches across 35 single-turn requests | 25 | 24 |
| Maximum scripted model dispatches per tested turn | 1 | 1 |

Baseline: `2ff62f7`. Run the same benchmark file in a separate worktree at
that revision. Timing is the median of run-level percentiles across
three interleaved runs, 40 classifications per query after two warmups,
on Linux with Python 3.12.16 and SQLite 3.53.1. Prompt means count local
clarification and approval-only routes as zero and exclude the separate
deep-research pipeline. The Fake Provider dispatch sweep also excludes
deep research and the case with prior history. A prepared prompt need not
dispatch (e.g. if evidence is empty). No live calls occur. The original
agent benchmark remained at 340/340 with 100 scripted streams.

This suite measures the selected route and skill, not real answer quality
or language fluency. Phrase-level rules are intentionally limited:
negation, uncommon paraphrases, or a request combining text editing with
substantive analysis can still need clarification. Spanish coverage is
limited to the evaluated editing commands, not general Spanish routing.
