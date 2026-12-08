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
