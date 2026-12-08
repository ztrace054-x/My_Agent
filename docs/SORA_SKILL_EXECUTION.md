# SORA skill execution

The conversation engine uses advisory skills as untrusted reference text. A non-root operator can run two fixed, read-only tools against one approved artifact in an owner-private workspace. Evidence-report calculates the SHA-256 checksum, byte count and line count. Scope-roe calculates the byte and line counts. Review the result alongside the existing advisory skill when preparing evidence or scope documentation.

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

Submit `/skill <operation UUID>` as the whole message. A grant expires after 15 minutes and can authorize only its own operation in that conversation. Tool arguments come from the approved plan. Cancelling the turn also stops its active tool work. Repeating the command during the grant window returns the existing result or status without executing again. If execution fails, inspect local status before creating a fresh approval with a new operation ID. The chat answer is built from the validated local result without a provider call, and the command and result are excluded from later provider context.

## Execution and recovery

Each tool rechecks permission and uses a fixed isolated Python interpreter with a two-second execution deadline, 512,000-byte input cap and 4 KiB output cap. It resolves paths relative to an open directory descriptor and rejects traversal, symlinks, hard links, nonregular files, unsafe directory or file ownership and permissions, and sensitive-looking filenames. Results contain numeric metadata and, where requested, a checksum. In the two-step profile SORA rejects a change in file checksum between reads. Approval authorizes the reviewed artifact path, so keep the approved file stable while running the plan.

The private `skill-execution.sqlite3` in `~/.sora-skills` records operation IDs, fixed event and tool names, timestamps, terminal status and validated result metadata. Execution and audit records omit document text, paths and raw tool errors. The local UID is the trust boundary for the ledger and approvals. An identical operation UUID returns its recorded terminal result or running state. Reuse of the UUID for a different plan fails. Steps are never retried automatically. An abrupt process kill or inability to finish writing the ledger can leave a running reservation. After confirming that the original executor has stopped, start a separately reviewed operation with a fresh UUID if the work is still needed.

The executor supports fixed metadata tools only. It grants no shell, network, external target access, or file changes. Other skills remain advisory. The private ledger also holds the plan for each live conversation grant, including its workspace and artifact path. Those fields are cleared from expired rows when creating a new grant. Audit events omit those fields.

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

Grounded catalog entries cannot add execution steps. Local artifact
execution still requires a fixed tool contract and an exact approved plan.
The typed worker validates its arguments again before opening the artifact
and enforces the existing time and byte limits. Manifests cannot add a
dynamic handler or bypass the owner approval policy.
