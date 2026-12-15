# Engineering note review · 2026-12-15

Compared 55 proposals with 67 bundled packs. Fourteen proposals informed
11 new English notes. The remaining 41 are excluded from staging. These
files live outside the release inventory and the active pack catalog. No
automatic ingestion, sharing or skill registration occurs.

The [manifest](manifest.json) records the proposal IDs without their common
prefix, primary source, attribution, rights basis, local SHA-256 and review
period. The notes use original text. No external code, examples, datasets,
diagrams or verbatim passages are included. A software license alone was
not treated as a license to reproduce documentation.

## Review and import

Inspect the selected text, source and digest against the reviewed commit.
Recheck rolling sources by 2027-03-14. After separate owner approval, import
one note through the existing private CLI. For example, from the source root,
with an explicit approved database path and the locked Python environment,

```sh
python -m app.conversation.knowledge_cli --db "$MY_AGENT_DB" ingest \
  docs/knowledge-review/venv-portability.md --approve \
  --version "Python 3.12 review 2026-12-15" \
  --url https://docs.python.org/3.12/library/venv.html
```

This creates an ordinary private document. Its expiry is manual. Review or
remove it by the deadline. Managed sync and automatic freshness filtering
require separate pack promotion. Neither the example nor a proposal grants
approval.

## Source and semantic decisions

Each number below identifies a proposal within the named group. Rejection
means the item was unsuitable as an additional standalone technical note.

| Group | Accepted into staging | Excluded and reason |
| --- | --- | --- |
| durability | None | 1, 5, 6 depend on SORA authority and task policy. 2 requires a project-specific cache key. 3 overlaps cancellation and unknown outcomes. 4 combines deterministic replay with a test mandate. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence) describes checkpoints, without establishing these SORA policies or documentation reuse terms. |
| context | 1, 5 form [a controlled position experiment](context-position.md). [Liu et al.](https://aclanthology.org/2024.tacl-1.9/) report model-dependent position effects. | 2 restates that same motivation. 3, 4 and 6 are local packing, exception and revision rules outside the study's result. |
| evidence | 2, 6 form [a claim and chunk check](claim-scoring.md) from the [RAGChecker paper](https://arxiv.org/abs/2408.08067), independent of the repository license. | 1 duplicates the existing evaluation stages. 3 needs a separate contradiction rubric. 4 and 5 duplicate the rag pack's source and abstention checks. |
| mcp | None | 1, 2, 4, 6 overlap resources and the inert resource contract. 3 overlaps cursor. 5 overlaps abort and mcp-cancel. 7 overlaps mcp-init. Checked [resources](https://modelcontextprotocol.io/specification/2025-11-25/server/resources) and [lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle). |
| database | 3 [WAL snapshots](wal-snapshot.md), 4 [thread ownership](sqlite-threads.md), 6 [result codes](sqlite-errors.md). Corrected the latter two references to the driver and error catalog. See also the [backup API](https://www.sqlite.org/backup.html). | 1 overlaps sqlite. 2 adds an application timing policy beyond the driver documentation. 5 overlaps binding. |
| transport | 2 [method semantics](http-intent.md), 3 [representation metadata](representation.md), using [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html). | 1 and 4 repeat local verification and failure reporting rules. 5 duplicates timer. 6 describes a deployment evidence boundary outside HTTP semantics. |
| qa | 2 [socket path budgeting](socket-path.md) from Linux unix(7), with an explicit portability qualification. | 1 combines pytest storage with an unrelated Git guard. 3–6 concern Git, reruns, sign-in and simulated providers. The cited socket manual does not support them. |
| release | None | 1, 3, 4 are already in release and regression procedures. 2 overlaps digest. 5 and 6 concern selection races and builds. The cited AbortController page establishes neither. |
| python | 2 [virtual environment portability](venv-portability.md) from the Python 3.12 venv reference. | 1 matches the ExitStack behavior and partial acquisition test already in stack. |
| frontend | 1 [accessible status](accessible-status.md) with original testing guidance based on W3C SC 4.1.3. | 2 duplicates the existing delayed entry-focus regression. The frame timing is application-specific. |
| ops | 1, 2 form [service readiness](service-ready.md). The systemd manual distinguishes service types and intentional stops. Application probes are local recommendations. | None |

Check provenance before reuse. SQLite provides a [public-domain statement](https://www.sqlite.org/copyright.html).
Python publishes its [license terms](https://docs.python.org/3.12/license.html).
See also [WAI attribution guidance](https://www.w3.org/WAI/about/using-wai-material/)
and the [IETF Trust notice](https://www.rfc-editor.org/rfc/rfc9110.html#name-copyright-notice).
Other works are factual references only. No license grant for redistributing
the underlying research papers or manuals is assumed.
