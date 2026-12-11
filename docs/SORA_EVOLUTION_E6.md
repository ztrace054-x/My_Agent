# Project EVOLUTION: final evaluation baseline

E6 is evidence consolidation, not a production change. The program remains
feature-frozen. The reviewed baseline is `587d7fc3535069d28bca81958dbbbe73db768d8b`,
the [merge of #100](https://github.com/ztrace054-x/My_Agent/pull/100).
Post-merge [backend/frontend](https://github.com/ztrace054-x/My_Agent/actions/runs/48791898350)
and [release rehearsal](https://github.com/ztrace054-x/My_Agent/actions/runs/48791898387)
passed. Browser results are revision-bound and must not be inherited.

## Reproduce an offline checkpoint

Use the Python 3.12 lock in a clean worktree, with no owner data, provider API
keys or real upstream requests. Invoke the existing suites from the repository
root. Timing excludes startup, live model/network latency and actual provider
token measurements. Each timed suite uses its own workload; comparisons within
an identical suite are meaningful, comparisons across the table are not.

```sh
export SORA_RAG_LIVE=0 SORA_LIVE_IDENTITY=0
for suite in agent_intelligence_eval evaluate_chat_routing evaluate_memory_context \
             evaluate_retrieval_relevance evaluate_context_selection evaluate_research_evidence \
             evaluate_advisory_cache evaluate_failure_recovery research_resource_eval; do
  python -m "scripts.$suite" --samples 30
done
PYTHONPATH=.:tests python tests/test_e5_remediation_evidence.py --samples 30
python -m pytest -q tests/test_e6_composed_boundaries.py
```

| Domain | E6 source-bound observation |
| --- | --- |
| Conversation and routing | 37/37 intents; 12/12 selected skills, no extra activations; classifier p50/p95 0.035/0.068 ms. Prompt tests check English guidance and context, not live response quality. |
| Private Memory | 25/25 labeled relevant records, 25/30 returned relevant, 6/6 stale cases rejected; mean 308 B Memory payload, 3,785 B assembled prompt; preparation p50/p95 0.737/1.028 ms. |
| Knowledge Base | Ranking retrieved and packed 9/9 labeled facts; search p50/p95 0.502/0.846 ms. Separate packing suite: 39/39 retained, 39/49 precision, 6/6 abstentions, mean 467 B evidence. |
| Research | 12/12 labeled decisions, packed 17/17 required facts, 12/12 valid published excerpts, zero unsupported fixture assertions; 15 scripted dispatches, mean 6,593 B prompt. Local p50/p95 0.839/2.512 ms. |
| Durable tasks | 360/360 consistent outcomes and duplicate prevention across 12 repeated recovery scenarios; zero real external actions. Separate focused tests cover stale resume, cancellation and scope/approval checks. |
| Defensive triage | 13/13 labeled remediation outcomes; no unsafe/unsupported candidate in the fixture; 11/11 supporting inventory links retained. p50/p95 3.087/3.578 ms for local triage plus export. |
| Public intelligence | The three new held-out owner journeys interleave private completion reads and independently approved Crossref, npm and Frankfurter lookups. Each permits exactly one mocked request, blocks reuse, and preserves the private projection, with no model calls or chat writes. Open-Meteo is covered by the established connector suite. |

The original intelligence suite passed 510/510 repeated samples across 17
cases. Do not sum it with related suite counts or treat it as a general
intelligence score. The broader selected source regression passed 148 cases;
one local backup test rejected cloud scratch because an ancestor `/tmp/.git`
was present. Keep that guard. The separately reported GitHub rehearsal is not
the same execution. No production defect was established. E6 adds a
composed owner-journey test, not a new capability or benchmark engine.

### Exact package and owner acceptance

A local archive of the pinned main SHA, branch label `main`, verified at
inner SHA-256 `95cb054092a4b50b5b4168a1c3498c1f5c7f72133268e8a4f8f5af51c0ddf96f`.
With imports bound to the verified extraction, E4 passed 12/12 and E5 plus
the E6 journeys passed 17/17 (14 E5 and 3 E6). This was not a browser run
or an owner-installed verification. Recreate the archive only with matching
source/toolchain, or use the independently approved digest of the exact CI
archive.

Historical authenticated-browser evidence includes the
[#93 M4 head](https://github.com/ztrace054-x/My_Agent/pull/93) and
[#97 E2 head](https://github.com/ztrace054-x/My_Agent/pull/97);
[#95](https://github.com/ztrace054-x/My_Agent/pull/95) records a historical
mock public lookup check. The current browser gate remains open. The cloud
Chromium wrapper lacks `/usr/lib/chromium/chromium`, and cloud Node is
24.24.0 rather than the pinned 24.22.3. Do not rerun these known blockers.

In one disposable owner-run acceptance on the current exact archive, run
the [release-bound browser gate](SORA_RELEASE_ACCEPTANCE.md#release-bound-offline-browser-gate)
with sandboxed Chromium and pinned Node. Keep the altered-asset negative
control. Separately record [E4 citations and conflict handling](SORA_DEEP_RESEARCH.md#release-bound-acceptance)
and [E5 scoped remediation](SORA_SECURITY_WORKSPACES.md#combined-e4e5-acceptance)
using their synthetic feature checks. Do not relabel a later browser result
as acceptance of an older artifact. Installed smoke, actual provider
tokens/quality, native device voice, configured MCP interoperability and VPS
recovery are independent. No live checks are implied.

### Engineering decision

Retain the local-first implementation, approved M4 UI and source-bound
approval model. Use [agent evaluations](SORA_AGENT_EVALUATION.md), the
[research guide](SORA_DEEP_RESEARCH.md), and the
[workspace guide](SORA_SECURITY_WORKSPACES.md) for pinned methods and source
references (including RAGChecker and OSV). Do not add an inference judge,
vector store, unattended operations, external-action replay or new
connectors for this milestone. Code and owner data require no migration
for E6. To roll back these evaluation artifacts after owner approval, revert
only the docs/test commit. Application rollbacks follow the existing
[backup and restore guide](SORA_BACKUP_RESTORE.md).
