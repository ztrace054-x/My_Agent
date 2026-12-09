# Cybersecurity knowledge packs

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

## Owner workflow

In **Knowledge Base**, expand **Cybersecurity knowledge packs**. Select a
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
- Offline tests exercise seven retrieval queries, one per pack, with
  all packs indexed. They also check local-only sharing, approval, duplicate
  rejection, provenance, freshness, tamper rejection, snapshot retirement,
  zero chunk writes for byte-identical reapproval, and coexistence with a
  synthetic CWE advisory. They do not measure live model reasoning or validate
  any production system.

```sh
python -m pytest -q tests/test_knowledge_packs.py
```
