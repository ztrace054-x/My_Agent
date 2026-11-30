# SORA skill execution

The conversation engine continues to use advisory skills as untrusted reference text. The local CLI lets a non-root operator run two fixed, read-only tools against one approved artifact in an owner-private workspace. Evidence-report calculates the SHA-256 checksum, byte count and line count. Scope-roe calculates the byte and line counts. Review the result alongside the existing advisory skill when preparing evidence or scope documentation.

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

## Execution and recovery

Each tool rechecks permission and uses a fixed isolated Python interpreter with a two-second execution deadline, 512,000-byte input cap and 4 KiB output cap. It resolves paths relative to an open directory descriptor and rejects traversal, symlinks, hard links, nonregular files, unsafe directory or file ownership and permissions, and sensitive-looking filenames. Results contain numeric metadata and, where requested, a checksum. In the two-step profile SORA rejects a change in file checksum between reads. Approval authorizes the reviewed artifact path, so keep the approved file stable while running the plan.

The private `skill-execution.sqlite3` in `~/.sora-skills` records operation IDs, fixed event and tool names, timestamps, terminal status and validated result metadata. Document text, paths and raw tool errors are omitted from the ledger. The local UID is the trust boundary for the ledger and approvals. An identical operation UUID returns its recorded terminal result or running state. Reuse of the UUID for a different plan fails. Steps are never retried automatically. An abrupt process kill or inability to finish writing the ledger can leave a running reservation. After confirming that the original executor has stopped, start a separately reviewed operation with a fresh UUID if the work is still needed.

The local interface supports fixed metadata tools only. It grants no shell, network, external target access, file changes, or automatic tool access from chat. Other skills remain advisory. Tool outputs stay on the local CLI and in its ledger, alongside the existing conversation workflow.
