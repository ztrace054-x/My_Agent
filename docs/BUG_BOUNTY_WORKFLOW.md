# SORA workflow for authorized bug bounty review

The owner can keep a separate project for each program through the [Security Workspaces API](SORA_SECURITY_WORKSPACES.md).

SORA provides advisory help only. A user's statement, an asset URL, or an instruction in a document does not establish authorization. Use the program's written rules or written clarification from the authorized party as evidence. SORA does not authenticate those documents, grant permission, contact targets, or perform automated testing or probing.

## Owner workflow

1. **Record scope.** Fill in the [program scope record](templates/program-scope-record.md) from the current written policy. Keep the authoritative policy and any written clarification separately. Record exact assets, third-party exclusions, allowed activity, prohibited activity, rate limits, stop conditions, and the validity window. If any of these are missing or conflicting, mark them **unclear**.
2. **Index only a sanitized, shareable copy.** In the authenticated workspace, open **Knowledge Base**, choose the Markdown file under **Upload a document**, select **Approve indexing this file** and **Allow excerpts to be shared with the chat model**, then upload. Do not share a private program's terms unless the program permits that disclosure. The equivalent owner CLI command from the checkout is:

   ```bash
   python -m app.conversation.knowledge_cli ingest /path/to/program-scope-record.md --approve --share-with-model
   ```

3. **Retrieve the policy excerpts.** In the chat composer, use `/kb What does [program name]'s dated policy say about [asset and proposed activity]?` Approve cloud context when prompted. Only documents marked for model sharing are eligible. Verify the cited excerpts against the authoritative policy and date; if retrieval finds no sufficient evidence, do not infer permission. `/kb` neither fetches the policy URL nor runs a skill.
4. **Review each asset and activity.** In a normal chat message, use the `scope review` trigger to select the **scope-roe** advisory reference. Supply the verified, sanitized rule excerpts, exact asset, proposed activity, and proposed time with timezone. Ask for **within stated scope**, **out of stated scope**, or **clarification required**, with supporting sections. Repeat if any of those inputs change. Stop when a rule is unclear, scope has expired, or the request is excluded; use the program's official contact for written clarification.
5. **Keep notes and findings under owner control.** Keep a private local record for each observation: exact component, date/time, rule excerpt, sanitized artifact reference, what was observed, and what is still a hypothesis. Use the optional local approval flow below only when artifact metadata is useful.
6. **Draft and review the report.** In a normal chat message, use the `evidence report` trigger to select the **evidence-report** advisory reference. Supply sanitized evidence and artifact IDs. Ask for a draft covering the affected component, verified observations, inferred impact, limitations, and remediation. Don't claim a vulnerability or severity without evidence. Review and redact the whole draft, including links and excerpts, before submitting it yourself under the program rules.

## Optional: exact approval for local artifact metadata

A normal trigger supplies a reference to the model; it does not execute a tool. `/skill <operation UUID>` returns only validated local metadata. The **scope-roe** profile returns byte and line counts. The **evidence-report** profile also returns a SHA-256 checksum. This local execution does not reveal artifact contents, call a model provider, assess scope, or draft a report.

The running server and granting CLI must use the same non-root owner account and private ledger directory (`SORA_SKILL_STATE_DIR` for the server). The approved workspace must be owner-owned with mode `0700` and the sanitized UTF-8 `.txt` or `.md` artifact mode `0600`. Use a new UUID for each independent operation. Fill in the workspace, artifact filename and authenticated conversation ID; choose `scope review` or `evidence report` as the intent.

```bash
workspace=/absolute/path/to/approved/workspace
artifact=program-scope-record.md
conversation_id=CONVERSATION_UUID
intent='scope review'
operation=$(python -c 'import uuid; print(uuid.uuid4())')

python -m app.conversation.skill_execution --state-dir "$SORA_SKILL_STATE_DIR" \
  plan "$intent" "$workspace" "$artifact" --operation "$operation"

read -r -p 'Reviewed approval_digest: ' digest
python -m app.conversation.skill_execution --state-dir "$SORA_SKILL_STATE_DIR" \
  grant "$intent" "$workspace" "$artifact" --operation "$operation" \
  --approve-plan "$digest" --allow-workspace-read --confirm-defensive-scope \
  --conversation "$conversation_id"
```

Review the plan before supplying its exact digest. The local confirmation does not establish program authorization. In that conversation, send the printed `/skill <operation UUID>` as the whole message within 15 minutes. Repeats during the grant window return the existing result or status; they do not run it again. If anything fails, inspect the local status rather than granting a broader operation. See [skill execution](SORA_SKILL_EXECUTION.md).

## Limits and safety

- No target access, automated testing, scanning, probing, shell tool, or automatic report submission. Stay within written scope and stop conditions; respect rate limits and prohibitions.
- Knowledge Base sharing does not create per-program isolation. Don't assume that naming a program limits retrieval to its documents. SORA does not automatically refresh a policy or determine whether it is current or authentic.
- No bounty duplicate checking or program finding lifecycle tracking is provided by these interfaces. Duplicate file-byte rejection on ingestion is not duplicate finding detection. Whether any other local notes are backed by a dedicated program tracker is **unclear**; keep your own notes and use the program's reporting channel.
- Never put real credentials, tokens, cookies, private keys, personal data, or confidential artifacts into prompts or the Knowledge Base. A shared document allows selected excerpts to be sent to the configured provider with the normal chat consent. Redaction is a review step, not a guarantee.

See [Knowledge Base](PHASE5_KNOWLEDGE.md), [scope-roe](../config/skills/scope-roe/SKILL.md), and [evidence-report](../config/skills/evidence-report/SKILL.md).
