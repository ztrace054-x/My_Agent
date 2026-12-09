# Penetration Testing and Bug Bounty workspaces

Use a separate workspace for each engagement or program. Both types expose the
same owner-authenticated API. The workspace kind is fixed at creation. Project
IDs partition targets, authorization records, notes, plans, findings, evidence,
and history. Registered targets are labels for records and scope checks.
Workspace requests make no target connections.

## HTTP API

Requests use the existing owner session, origin rules, and JSON API headers.
Paths below start at `/api/v1/workspaces`. POST creates an immutable record
unless the endpoint is identified as a lookup. Created resources return 201 and
lookups return 200. Lists return up to 50 items.

| Method | Path suffix | Request and result |
| --- | --- | --- |
| GET | empty | List projects. Optional `?offset=0`. |
| POST | empty | Create from `kind` (`pentest` or `bug_bounty`) and `name`. |
| GET | `/{project}` | Project metadata. |
| GET | `/{project}/{kind}` | List records of that kind in sequence order. |
| POST | `/{project}/{kind}` | Append a record using the fields below. |
| GET | `/{project}/records/{id}` | Read one record in the project. |
| GET | `/{project}/history` | Append-only history with record ID, kind, parent, sequence and UTC timestamp. The project metadata supplies its creation timestamp. |
| POST | `/{project}/scope` | Look up `target` ID and `operation`. Returns `allowed`, `reason` and the applicable authorization ID when allowed. |
| POST | `/{project}/context/resolve` | Look up a `query` with the explicit boolean `include_shared_knowledge`. Returns notes and project memory. Set `include_evidence` or `include_public_intelligence` to opt into those sections. |

Record lists and history accept `?after=<seq>`. Use the last returned sequence
to continue. Sequence values can have gaps. Records return `id`, `project`,
`kind`, `parent`, `seq`, `created`, and `data`. A missing or foreign-project ID
returns 404. Invalid inputs return 400, a duplicate target returns 409, and a
plan outside the current scope returns 403.

| Record kind | Required fields |
| --- | --- |
| `context` | `text` |
| `target` | `host`, one exact DNS name or IP address |
| `authorization` | `target` ID, `written_permission`, `rules_of_engagement`, UTC `expires` in YYYY-MM-DDTHH:MM:SSZ format, `operations` list, and `approve: true` |
| `revocation` | `target` ID, `reason` |
| `plan` | `target` ID, `title`, `notes` |
| `finding` | `target` ID, `title`, `description` |
| `evidence` | `finding` ID, `name`, `text`. Response includes a SHA-256 digest of the stored UTF-8 text. |

Text bodies are capped at 8,000 characters and the existing HTTP body limit
also applies. Evidence is owner-supplied text. Review and redact it before
storing it. Findings and evidence can record prior observations independently
of the current authorization. The owner can still read historical records
after revocation.

## Authorization and context

An authorization records the owner's explicit confirmation of the supplied
written permission and Rules of Engagement. The owner checks the source and
interprets its legal and operational terms. The backend evaluates the
structured fields deterministically. It uses the latest authorization or
revocation for the exact target in that project. The grant must be unexpired
and list the requested operation. Wildcards, CIDRs, URLs, and implicit scope
inheritance are excluded. Grant, revocation, and plan writes serialize on the
same database transaction layer. Plan creation rechecks scope at write time
and stores the authorization ID used for that decision.

The operation registry covers `assessment_plan` and `evidence_review` for
advisory workflows. A scope result describes the current record and can change
after it is returned. The internal Workspaces service provides plan creation,
read-only scope evaluation, and explicit context resolution as separate entry
points. It shares SORA's tool-policy decision interface.

Context resolution returns up to three recent project notes, up to three
matches from existing owner memory under the project UUID, and optional
excerpts from the existing shared Knowledge Base. Workspace UUID memory is
private and excluded from regular chat context. Treat every returned text
field as untrusted data when rendering or preparing a model prompt.
Context resolution runs locally without invoking a model.

Project data is stored in the conversation SQLite database and covered by the
paired backup. Existing databases acquire the workspace tables on startup.


The context resolver ranks recent notes and optional evidence by relevant
terms within the authenticated project. Compressed results carry original
record IDs and character offsets. Evidence also retains its finding ID and
original SHA-256 digest. Full records remain available through the record
endpoint. Optional public intelligence comes from exact-ID cache matches.
All sections have separate UTF-8 context caps. Context resolution stays local,
and the HTTP route cannot write owner memory or send project context to a
provider.

## Import security artifacts

Open **Workspaces**, select a project with a registered target, and use
**Import security artifact**. Select the target ID, report format, and an
owner-provided UTF-8 file. Browse **Artifact imports** for the import history
or open **Findings** to see linked evidence. Nmap and HAR entries describe
observed services and traffic. All imported claims start unreviewed.

| Format | Accepted input | Stored observations |
| --- | --- | --- |
| `burp` | Burp Suite issue XML with an `issues` root | Issue title, narrative, reported severity and confidence, and CWE IDs |
| `nmap` | Nmap XML with an `nmaprun` root | Open port, protocol, and service name for the selected IP |
| `zap` | OWASP ZAP traditional JSON (`site` array) or XML (`OWASPZAPReport`) | Alert, risk, rule ID, CWE ID, and narrative for the selected site |
| `har` | Sanitized HAR 1.2 JSON | Distinct HTTP method and response status pairs for the selected host |
| `sarif` | SARIF 2.1.0 JSON with inline `message.text` results | Rule ID, reported level, and message |
| `evidence` | Version 1 structured JSON | Owner-supplied title, description, and evidence |

The importers use the [Burp XML export](https://portswigger.net/burp/documentation/desktop/running-scans/reporting/report-settings) and the [ZAP traditional XML format](https://www.zaproxy.org/docs/desktop/addons/report-generation/report-traditional-xml/).

Structured JSON requires exactly these keys and string fields.

```json
{
  "version": 1,
  "findings": [
    {
      "title": "Header policy observation",
      "description": "An owner-provided report recorded an unexpected header.",
      "evidence": "The synthetic fixture includes the header in its response summary."
    }
  ]
}
```

The owner-attested target for SARIF and structured JSON is the selected
registered target. For Burp, Nmap, ZAP, and HAR, only observations with
an exact canonical hostname or IP match enter that target's records. Nmap
matches addresses in the report without resolving names.

The importer validates the upload envelope and the fields each adapter reads.
Files are capped at 480 KiB, with up to 250 normalized observations before host
filtering, 40 levels of nesting, and 60,000 parser nodes. The parser rejects
XML entity declarations and never resolves external resources. Submit
sanitized reports, especially HAR and any free text. The importer keeps
selected fields, masks recognizable credentials, and drops raw exchanges,
URL contents, script output, SARIF locations, and filenames. It performs
no target connections or subprocess calls.

`POST /api/v1/workspaces/{project}/artifacts/import` takes exactly
`target` (registered target ID), `format` (table key), and `content`
(Base64 file bytes). The response includes the import `id`, `duplicate`,
`findings_created`, `evidence_created`, and `skipped` (observations for
other hosts). A new import returns 201 and an equivalent retry returns 200.
Invalid files or batches with no matching observations return 400. Inputs
that exceed size or complexity limits return 413.

`GET /api/v1/workspaces/{project}/artifact_import?after=<seq>` lists import
manifests. Each manifest identifies the format, target, digest of the
normalized redacted batch, and linked finding and evidence IDs. The
transaction reuses exact normalized findings within the target and exact
evidence text within each finding. Equivalent batches reuse their manifest.
Each newly created evidence record retains its own text digest. Manifests
and records use the existing SQLite schema and backup.

Select **Include matching workspace evidence** in **Resolve project context**
to retrieve project-local excerpts. In **Analysis**, the existing
`evidence_review` scope grant enables evidence reports and owner review.
**Load project memory, shared knowledge and cached advisories** resolves
background references from the existing local retrieval and exact-ID
vulnerability cache. Reported severity and advisory matches leave the review
decision to the owner.
