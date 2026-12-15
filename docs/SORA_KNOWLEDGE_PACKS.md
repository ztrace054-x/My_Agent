# Technical and security knowledge packs

These small, independently written notes give SORA background for defensive
review. They are not standards text, proof about a deployment, or advisories
about a particular installed version. Nothing is automatically ingested,
shared, refreshed, downloaded, or executed.

| Pack ID | Reviewed source |
| --- | --- |
| `api-resource-limits` | [OWASP API Security Top 10 2023, API4](https://api-security.owasp.org/editions/2023/en/0xa4-unrestricted-resource-consumption/) |
| `web-cookie-controls` | [OWASP ASVS 5.0.0, V3](https://asvs.owasp.org/downloads/) |
| `server-authorization` | [MITRE CWE-862, catalog 5.0](https://cwe.mitre.org/data/definitions/862.html) |
| `authenticator-assurance` | [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html) |
| `secure-code-review` | [NIST SP 800-218 (SSDF 1.1)](https://csrc.nist.gov/pubs/sp/800/218/final) |
| `dependency-alert-coverage` | [GitHub Docs dependency graph limits](https://docs.github.com/en/code-security/reference/supply-chain-security/troubleshoot-dependabot/dependency-graph-errors) |
| `postgresql-hba` | [PostgreSQL 18 host authentication](https://www.postgresql.org/docs/18/auth-pg-hba-conf.html) |

## Technical collection and incremental updates

The [release catalog](../config/knowledge-packs/catalog.json) holds 60 English technical notes including the original 16 and the seven earlier defensive packs separately. Authors wrote short explanations and checks. No upstream code or repositories are bundled. Each record identifies the publisher, source URL, release line or review snapshot, rights, revision, review period and local file SHA-256. The local hash covers the note, not the changing publisher page.

Source terms include the [PSF license](https://docs.python.org/3.12/license.html), [Node.js license](https://github.com/nodejs/node/blob/v22.x/LICENSE), [TypeScript handbook license](https://github.com/microsoft/TypeScript-Website/blob/v2/LICENSE), [MCP specification terms](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/LICENSE), [Agents SDK license](https://github.com/openai/openai-agents-python/blob/main/LICENSE) and [OpenAI Cookbook license](https://github.com/openai/openai-cookbook/blob/main/LICENSE). Retain attribution for adapted material. Recheck rolling sources before the catalog review deadline. Updates are reviewed locally and shipped with a release. No background crawler checks upstream sites.

Under **Update selected packs**, enter comma-separated IDs such as `queue,drain`. Preview the selected versions and approve separately. A changed copy becomes local-only. Unchanged copies retain their sharing setting. Retired items stay retired. Missing or overdue packs are excluded from new retrieval. Preview again after a partial failure to resume from committed documents. Unchanged packs skip file reads and reindexing. Deletion remains a separate confirmed operation.

The same preview is available through `python -m app.conversation.knowledge_cli sync-packs queue drain`. To apply, repeat with `--approve --snapshot DIGEST` from that preview. Authenticated `POST kb/sync` takes an array named `ids` and optional paired approval and snapshot. Read per-item results even on HTTP success.

**Compare local evidence** groups two to four searches with distinct citations and reports missing evidence per topic. **Guided checks** suggests steps only for current, explicitly indexed references. Custom comparisons can include private uploads. Both stay local. A suggested check does not establish execution or compatibility.

The comparison looks at up to eight candidates per topic and cites at most
two. A second document can replace a repeated source when it covers at least
the same literal query terms with the same match type. Case, indentation and
section headings distinguish excerpts. Replacing a file preserves its
document ID and allocates new chunk IDs before removing the previous text.
Citations are turn-local. A replacement does not archive earlier bytes.

### Reproducible evaluation

Run `python -m scripts.evaluate_cognition dev` or `heldout` against disposable stores within the review window. Add `--baseline` to restrict coverage to the original 16. The 24 development and 50 held-out labels specify required documents. The evaluator counts candidate coverage separately from packed coverage. Citation validation checks literal chunk, source URL, version and order. This measures retrieval, not model answers. No model is called.

| Held-out questions | Complete positive | Multi-source | Correct empty | Relevant citations | Serialized bytes |
| --- | --- | --- | --- | --- | --- |
| Original ranker, expanded pre-correction catalog | 44/44 | 7/7 | 6/6 | 51/86 | 63,868 |
| Candidate first run | 43/44 | 6/7 | 6/6 | 50/59 | 42,704 |
| Original ranker, corrected catalog | 44/44 | 7/7 | 6/6 | 51/86 | 63,991 |
| Candidate regression rerun | 44/44 | 7/7 | 6/6 | 51/58 | 42,175 |

The first run exposed a missing second source because the mock module name occurred only in attribution. Pagination also ranked below generic MCP client matches. Named the module in the note and clarified the next-page operation. The rerun uses those known cases. Seven secondary citations remain outside the required set. The questions emphasize additions and the absent cases have little overlap with the corpus.

### Secondary citation review

On the same 67-pack lexical fixture, six extra references came from weak
overlap in examples about directories, connections, requests, digests,
stream writes and byte counts. A stronger single-topic result now suppresses
weak secondary matches that add no distinct topic. Owner documents, semantic
matches and equal coverage retain their separate handling. The unittest
cleanup passage still ties on reverse-order resource cleanup and remains
outside the ExitStack label. The labels were unchanged.

The resulting run found and packed all required references for 44/44
positive cases including 7/7 multi-source cases. All six negatives were
empty. Required citations accounted for 51/52 versus 51/58, with 37,955
serialized bytes versus 42,175. These are regression results on known cases.

For same-name versioned documents, one explicit numeric edition such as
`v1.0` or `version 2.0` prioritizes the matching edition among eligible
results. This does not infer supersession or fetch missing revisions.
Extractive answers reject clipped numeric ranges such as a lone upper bound
taken from a span of days. This boundary check cannot establish entailment
for arbitrary prose.

[Staged engineering notes](knowledge-review/README.md) require owner review
and are excluded from these results.

### Inactive procedure proposals

- Review a changed note by checking publisher rights and version, staging a local replacement, comparing the old and new citations, then confirming retirement and retry behavior in a disposable index.
- Investigate a missed source by comparing query terms to body and heading independently of attribution. Verify a second source survives packing and an unrelated upload cannot supply a guided check. Add a regression before approval.

## Owner workflow

In **Knowledge Base**, expand **Technical and security knowledge packs**. Select a
pack and preview its complete note, source, revision, review dates, rights and
checksum. Approve indexing for local search. Sharing quoted excerpts with the
model and replacing an indexed copy are separate choices. To change sharing
on an existing copy, preview it again and explicitly select replacement and
the desired sharing setting.

The approved-document list shows the installed revision and current
retrieval eligibility for indexed packs. Catalog freshness in the preview
describes the bundled copy. Retirement remains in the owner-local CLI.

The CLI is available from the reviewed checkout or release with the same database as SORA.
Inspect `config/knowledge-packs/<id>.md` and its catalog entry before import.

```sh
python -m app.conversation.knowledge_cli packs
python -m app.conversation.knowledge_cli ingest-pack api-resource-limits --approve
python -m app.conversation.knowledge_cli search "API request limits and page size" --document <id-returned-by-import>
```

The first import is local-only. To share that one pack with the configured
model, explicitly reimport it with `--approve --replace --share-with-model`.
To make it local-only again, reimport with `--approve --replace` (no share flag)
while the pack is current, or remove the indexed record with the existing
owner-approved delete command. Replacement preserves the document ID.
Unchanged bytes keep their chunk IDs and do not rebuild the index.
Changed bytes get new chunk IDs, so an earlier citation cannot identify
replacement text. Same-source reimports without replacement and duplicate
bytes across sources are rejected.

Once shared, notes can appear in `/kb` and evidence-grounded reviews such as
`API security review: page size and upload limits`. The same relevance ranking,
excerpt and byte limits, exact-quote validator, and private-data exclusions
apply. Nothing is attached to every turn, and there is no new model call.
Public advisory records still come from the existing local vulnerability cache
with their own citations. A pack marked `SORA-reference-…` is an original SORA
summary: the excerpt is from the note, not a verbatim quote from its cited source.

## Maintenance and limits

- The shipped catalog records publisher, source URL and edition (including
  unversioned vendor docs), note revision, reviewed date, review-by date, rights,
  and SHA-256. `packs` reports freshness by UTC date without opening the database.
  Imports fail before indexing for unlisted, changed, future-dated, or overdue
  packs. The digest checks consistency with the reviewed release; it is not
  publisher authentication or a substitute for verifying the release.
- Recheck the primary source and expected release/edition at each review.
  Update the notes, revision, dates and digest together; submit them for review.
  Indexed copies remain snapshots. Search, RAG and new reports exclude a
  managed pack outside its review window or whose indexed checksum, version,
  or URL no longer matches the current bundle. A missing or invalid catalog
  excludes managed packs without disabling ordinary owner documents. Fresh or
  updated catalog metadata never applies to an indexed copy automatically;
  preview and approve replacement. The local `list` command reports
  `current`, `overdue`, `scheduled`, `superseded`, `unavailable`, or `retired`.
  The listed `share` is the stored approval, not current retrieval eligibility.
- To retain an indexed pack without allowing retrieval, use the owner-only CLI.
  Review the document and its current `retirement_snapshot` in `list`, then run:
  `python -m app.conversation.knowledge_cli retire-pack DOCUMENT_ID --snapshot SNAPSHOT --approve`.
  Retirement is transactional, revokes sharing, and keeps the document, its
  original version metadata and chunks. A stale snapshot is rejected.
  To reactivate, explicitly reapprove and replace it with a currently reviewed
  pack; sharing is off unless separately selected. The existing explicit
  `delete` remains a separate permanent operation. No pack is purged on expiry.
- Older finalized reports or prompts already assembled for an in-flight turn
  are not rewritten. This is not a revision archive: changed text replaces
  the old indexed body, while retirement retains the current indexed body.
  Ordinary uploads have no inferred expiry. Public advisories and scoped Memory
  retain their existing freshness, correction, and conflict behavior; distinct
  eligible sources are not collapsed into a single claim.
- The pack text is original SORA prose. Only source names, identifiers and links
  are recorded; no upstream text, figures, code, tests, or standards tables are
  distributed. Any future upstream reuse requires a separate license review and
  the applicable notices before adding it.
- Catalog checks, file bounds, the existing secret filter, and the untrusted
  evidence and quote boundaries are complementary. They are not a detector
  for every form of prompt injection or semantically duplicate content.
- Offline tests exercise seven original defensive retrieval queries, with
  all packs indexed. They also check local-only sharing, approval, duplicate
  rejection, provenance, freshness, tamper rejection, snapshot retirement,
  zero chunk writes for byte-identical reapproval, and coexistence with a
  synthetic CWE advisory. They do not measure live model reasoning or validate
  any production system.

```sh
python -m pytest -q tests/test_knowledge_packs.py
```
