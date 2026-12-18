# Supplied reports: local preview, import and source lineage

ORBIT III extends the existing authenticated Workspaces **Artifact review**
and **Import security artifact** surfaces. No new connector, provider,
network destination, scope grant or package is required. Preview does not
write records. Import continues to use the selected existing workspace and
target. Approval is not permission to test any target.

- **Generic CSV:** Select Document or source file and choose a .csv document
  for a table summary. SORA counts up to 250 rectangular data rows and 32
  columns, and displays at most eight redacted data rows. Fields are literal
  text; spreadsheet expressions are neither evaluated nor exported as CSV.
- **Finding CSV:** Select Structured evidence CSV in preview or import.
  A UTF-8 header must contain title, description and evidence (any order),
  with optional severity and confidence. Accepted reported labels are
  informational/low/medium/high/critical/unspecified for severity and
  tentative/firm/certain/low/medium/high/unspecified for confidence.
  Missing labels stay unknown. The same normalized row is not a second
  independent observation. Markdown and JSON exports distinguish scanner-
  reported labels from owner risk and actual remediation verification.
- **Existing formats:** Saved Burp XML and structured JSON reports remain
  available. Generic JSON now rejects duplicate members, NaN/Infinity and
  overflowed floats rather than presenting an ambiguous artifact. Local PDF
  text extraction still uses the existing bounded system tools; it does
  not OCR scanned PDF pages. Markdown, diagnostic logs and source remain
  literal/redacted. Supplied Bengali text stays intact.

The existing normalized SHA-256 identifies an import group. Separately,
up to 16 SHA-256 values of distinct observed raw inputs are retained in
ingest order, even when their normalized findings match. These are observed
versions, not a claim that one vendor version supersedes another. Exact
reuploads are idempotent. To avoid silent loss the import refuses a
17th variant; it does not prune old references.

New evidence also records the original import's raw SHA-256 and its
one-based adapter record number, counted before target filtering and
deduplication. That record number is not a PDF page, XML line or CSV
physical line number. No raw file is saved by this path. Keep the original
privately if the receipt must later be independently checked. Older
evidence keeps its original references; do not attribute a newly
available hash retroactively. A normalized digest, a source hash or a
source-reported confidence label does not establish independent verification.

Reports remain Markdown/JSON, local and owner-approved before finalization.
An owner may print an inspected document to PDF outside SORA; there is no
new native PDF exporter or automatic sharing. Existing approved remediation
guidance and evidence baselines remain unchanged.
