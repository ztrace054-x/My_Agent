# SORA skill execution

The conversation engine uses advisory skills as untrusted reference text. A non-root operator can run fixed, read-only tools against one approved artifact in an owner-private workspace. Evidence-report calculates the SHA-256 checksum, byte count and line count. Scope-roe calculates the byte and line counts. Review the result alongside the existing advisory skill when preparing evidence or scope documentation.

The registry describes the tools, input and output schemas, and required permissions. Plans select a supported skill from an explicit operator intent and list the ordered tool steps. The exact approval digest binds the operation ID, local UID, skill, tool order, workspace path and directory identity, and artifact path. Plan from the local shell after reviewing the scope and the file. Document text and model responses have no access to the local approval interface. The scope flag records the operator's explicit confirmation of authorized defensive use.

## Local workflow

Run from the application checkout. Use a dedicated workspace you own with mode `0700`, including any nested directories. Put the approved UTF-8 `.txt` or `.md` artifact there with mode `0600`. Assign a fresh UUID for each independent task and use the same UUID on retries.

```bash
python -m app.conversation.skill_execution discover --intent 'evidence report'
operation=$(python -c 'import uuid; print(uuid.uuid4())')
workspace=/absolute/path/to/approved/workspace
python -m app.conversation.skill_execution plan 'evidence report' "$workspace" artifact.txt --operation "$operation"

read -r -p 'Reviewed approval_digest: ' digest
python -m app.conversation.skill_execution run 'evidence report' "$workspace" artifact.txt \
  --operation "$operation" --approve-plan "$digest" \
  --allow-workspace-read --confirm-defensive-scope
python -m app.conversation.skill_execution status "$operation"
```

Use `python -m app.conversation.skill_execution cancel "$operation"` from another terminal while a task is running, or interrupt the foreground process. Use the same `--state-dir` before the subcommand if you configured a different ledger directory.

## Optional conversation execution

Set `SORA_SKILL_STATE_DIR` for the SORA process to the absolute path of the private skill ledger directory. The server and the granting CLI must run under the same non-root OS user. Use the same directory for both. With the setting absent, chat cannot dispatch skill operations.

Plan and review the operation as above. Then grant the exact digest to the UUID of the intended conversation through the local CLI. The command prints an expiry and the exact command to submit in that authenticated conversation.

```bash
python -m app.conversation.skill_execution --state-dir "$SORA_SKILL_STATE_DIR" \
  grant 'evidence report' "$workspace" artifact.txt --operation "$operation" \
  --approve-plan "$digest" --allow-workspace-read --confirm-defensive-scope \
  --conversation "$conversation_id"
```

In a saved chat, open **Cybersecurity skills and chat help** to see its conversation
ID. Use that ID in the local grant command. Paste the approved operation ID
into **Use a granted operation** to draft the chat command, then review and send
it. Leave the optional question blank for a local result. A question asks for
a grounded review using the configured provider and its normal consent flow.
The browser cannot create local plans or grants.

You can also submit `/skill <operation UUID>` as the whole message. A grant expires after 15 minutes and can authorize only its own operation in that conversation. Tool arguments come from the approved plan. Cancelling the turn also stops its active tool work. Repeating the command during the grant window returns the existing result or status without executing again. If execution fails, inspect local status before creating a fresh approval with a new operation ID. The chat answer is built from the validated local result without a provider call, and the command and result are excluded from later provider context.

## Execution and recovery

Each tool rechecks permission and uses a fixed isolated Python interpreter with a two-second execution deadline, 512,000-byte input cap and 4 KiB output cap. It resolves paths relative to an open directory descriptor and rejects traversal, symlinks, hard links, nonregular files, unsafe directory or file ownership and permissions, and sensitive-looking filenames. Results contain fixed counters and, where requested, a checksum. In the two-step profile SORA rejects a change in file checksum between reads. The original metadata profiles authorize the reviewed artifact path. The inspection profiles also bind the approved bytes to an owner-provided checksum.

The private `skill-execution.sqlite3` in `~/.sora-skills` records operation IDs, fixed event and tool names, timestamps, terminal status and validated result metadata. Execution and audit records omit document text, paths and raw tool errors. The local UID is the trust boundary for the ledger and approvals. An identical operation UUID returns its recorded terminal result or running state. Reuse of the UUID for a different plan fails. Steps are never retried automatically. An abrupt process kill or inability to finish writing the ledger can leave a running reservation. After confirming that the original executor has stopped, start a separately reviewed operation with a fresh UUID if the work is still needed.

The executor runs fixed handlers inside the isolated worker. The worker blocks Python socket and process operations. The handlers read the single approved artifact and perform no target testing, code execution, package installation or file changes. The private ledger also holds the plan for each live conversation grant, including its workspace and artifact path. Those fields are cleared from expired rows when creating a new grant. Audit events omit those fields.

## Approved artifact inspection

Use a dedicated owner-private workspace and place one reviewed UTF-8 artifact
inside it. The local controller accepts these formats.

| Local plan intent | Format | Summary |
| --- | --- | --- |
| Secure code review | Python `.py` | AST counts for imports, assertions and bare exception handlers |
| Dependency security review | `package.json`, `requirements.txt`, or `requirements-<name>.txt` | Recognized numeric exact pins and other declarations, including pip directives |
| Security configuration review | JSON object in `.json` | Recognized top-level booleans for `debug`, `verify_tls`, and `secure_cookies`, with counts for the flagged values |
| Web security review | Owner-sanitized HAR 1.2 in `.har` | Counts of observed transactions, redirects, status unavailable, and client and server errors |
| Security log review | JSON objects, one per line in `.jsonl` | Counts of `authentication_failure`, `access_denied`, `account_locked` and unclassified `event` strings |

Review the file outside SORA and compute its SHA-256 with your local tooling.
Pass `--artifact-sha256 <checksum>` to each `plan`, `run`, or `grant` command
for these profiles. The plan digest binds that checksum along with the existing
operation, workspace identity, path and tool step. Planning does not open the
artifact. The worker rejects changed bytes before parsing. Each step has a
256 MiB address-space limit in addition to the existing time and byte limits.

Inspection emits only its defined counters and the checksum. Source text,
package names, header values, URLs, log messages and configuration values
are excluded from output. Keep raw captures out of the workspace and sanitize
them before approval. The parsers do not resolve dependency includes or
registries, load configuration includes, or follow references in captures.

The existing `/skill <operation UUID>` command still returns a deterministic
local summary without calling a model. To use the summary with a grounded
security skill, explicitly send
`/skill <operation UUID> review <question>` in the granted conversation while
the grant is current. That turn may send the counters and their operation,
tool and checksum provenance to the configured inference provider. It uses
the same bounded shared Knowledge Base and optional local advisory cache
as other grounded reviews. Include a relevant CVE, CWE, GHSA or OSV ID in the
question when known. Matching uses the existing ID-driven advisory lookup.
Manifest counters describe declarations. Use approved installed-version
evidence for applicability and component-level triage. A zero counter does
not establish that a control is effective or an issue is absent.

## Grounded defensive skills

The same registry selects read-only defensive skills from an owner's current
chat request. Use phrases such as `CVE analysis`, `security advisory`,
`assess evidence`, or `remediation guidance`. Whole CVE and CWE identifiers
select vulnerability interpretation when there is no more specific named
trigger. Explicit `/skill`, `/kb`, and `/research` routes retain priority.

The skill uses the reasoning engine and retrieves at most four evidence excerpts
from the owner-approved shared Knowledge Base and, when configured, the
[public vulnerability cache](SORA_VULNERABILITY_INTELLIGENCE.md). Load relevant vendor advisories or
redacted evidence into the Knowledge Base and explicitly approve sharing
when appropriate. The skill strips project memory selectors from retrieval
and the provider prompt. It leaves private workspace records, private memory,
and prior chat turns outside this evidence path. Use the workspace context
resolver for project-private notes and memory. The normal conversation path
continues to use owner-approved memory.

A grounded turn uses one model call at most, the existing provider deadline
and prompt limit, up to 3,200 UTF-8 bytes of evidence, and a 768-token output
request. A separate 6,144-byte response cap applies even if a provider ignores
the token limit. The validator accepts at most four exact excerpts of up to
300 characters each and renders their existing document and chunk provenance.
Missing evidence, malformed output, and unverified quotes produce an
insufficient-evidence result. Detection-based redaction screens the query and
excludes retrieved rows with apparent credentials. Review material before
sharing it with the configured inference provider.

The operational log records the selected skill and version, turn and request
IDs, and terminal outcome. Tool execution keeps its separate private audit
ledger. Diagnostic records omit query content, paths, excerpts, and raw model
or worker output. Grounded skills consult the existing local index and can
use the configured model. They make no advisory lookups, network tool calls,
or target requests. Cite the source date when judging whether an advisory
might have changed.

### Owner-reviewed extensions

Add a reviewed entry under `config/skills/catalog.json` and a UTF-8
`config/skills/<name>/SKILL.md` under the same trusted installation. For a
grounded skill use `compatibility: "text-only-v1"`, `grounded: true`, a
numeric dotted version, distinct triggers, and an empty dependency list.
Keep the reference within 2,000 bytes. The optional `identifiers` list
assigns one of the supported identifier families to a single grounded skill.
Restart the server to load catalog changes. Run
`python3.12 -m app.conversation.skill_execution discover --intent '<example>'`
to inspect the selected capability, schemas, and applicable budgets.

A grounded catalog entry can advertise only its reviewed, hardcoded inspection profile. Local artifact execution requires a fixed tool contract and an exact approved plan.
The typed worker validates its arguments again before opening the artifact
and enforces the existing time and byte limits. Manifests cannot add a
dynamic handler or bypass the owner approval policy.

### Specialized defensive reviews

Use a focused chat phrase to select one review. The chat help control offers
the installed skill descriptions and inserts the selected grounded review cue
as an editable message draft. Bengali equivalents are listed in
the [catalog](../config/skills/catalog.json). Plain topic names are not review
requests. When two explicit review intents match, chat asks which to do first
without calling a model. A public advisory identifier alone still routes to
vulnerability interpretation; it can also supply evidence to an explicit review.
`/kb`, `/research`, and local approval IDs keep their existing behavior.

| Chat phrase | Useful approved evidence | Design references |
| --- | --- | --- |
| Web security review | Browser-facing handler and effective cookie, origin or encoding controls | OWASP ASVS |
| API security review | Endpoint contract, corresponding handler and resource limits | OWASP API Security Top 10, OWASP ASVS |
| Authentication review | Sign-in, recovery and session lifecycle configuration | NIST SP 800-63B-4, OWASP ASVS |
| Access control review | Permission policy and server-side enforcement by action, resource and workspace | OWASP ASVS, OWASP API Security Top 10 |
| Secure code review | Code excerpts with revision, path or symbol | NIST SSDF, CWE root-cause guidance |
| Dependency security review | Reviewed lockfile or inventory and version-specific advisories | NIST SSDF, existing advisory cache |
| Security configuration review | Redacted effective settings and deployment precedence | OWASP ASVS, NIST SSDF |
| Threat modeling review | Design, assets, actors, trust boundaries and assumed controls | OWASP Threat Modeling, NIST SSDF |

**Sources.** The skill text is independently authored and does not import upstream
skill or standards text. References for maintainers: [OWASP ASVS](https://asvs.owasp.org/),
[OWASP API Security Top 10 (2023)](https://api-security.owasp.org/editions/2023/en/0x11-t10/),
[OWASP Threat Modeling](https://community.owasp.org/Threat_Modeling),
[MITRE CWE root-cause guidance](https://cwe.mitre.org/documents/cwe_usage/guidance.html),
[NIST SP 800-63B-4](https://csrc.nist.gov/pubs/sp/800/63/B/4/final), and
[NIST SP 800-218 (SSDF 1.1)](https://csrc.nist.gov/pubs/sp/800/218/final).
These are design references, not evidence about an application or URLs loaded at runtime.

**Boundaries and limitations.** Only the selected focus is loaded (at most 2,000
bytes), with the existing shared Knowledge Base retrieval and optional local
advisory cache (up to four evidence excerpts / 3,200 evidence bytes). Private
Memory, prior chat, and workspace records are not evidence for this route; no
Memory writes, artifact reads, cache refresh, or target testing occur on ordinary advisory turns.
With no selected evidence there is no model call. Otherwise the existing
one-call limit and exact-quote citation validator apply. Output is an extractive
review: remediation is cited only when supported by approved sources; partial,
conflicting, or missing evidence is not a verified finding or a standards
compliance verdict. Offline fixtures test routing and boundaries, not live-model
analysis quality or coverage of free-form requests.
