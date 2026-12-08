# Codex instructions for SORA

SORA (MY_AGENT) is Saad's single-owner, local-first assistant for security-minded
engineering and authorized bug bounty work. The private repo is
`ztrace054-x/My_Agent`. Use English for communication, code, commits, PRs, and
docs. SORA replies in English and keeps security guidance defensive, scoped, and
redacted.

## Task workflow

- Load only task-relevant context. Search before opening large files. Use
  `docs/HANDOFF.md` for the project map and pending work and `docs/PROGRESS.md`
  for shipped changes when relevant. Leave status in those docs.
- Consult the relevant reference only when needed. Use `docs/SORA_BACKEND.md`
  for the API, `docs/SORA_OWNER_AUTH.md` for auth, `docs/DATA_MODEL.md` for state,
  `docs/BUG_BOUNTY_WORKFLOW.md` for written scope, and `docs/GEMINI.md` for Gemini.
  Avoid unrelated historical docs, generated assets, lockfiles, and legacy
  verification material.
- Resolve routine ambiguities and disclose material assumptions. Ask before
  deleting data, touching secrets or `.env`, or expanding scope. Keep changes
  focused and reuse existing implementations. Avoid redundant audits and
  unrelated refactoring.
- Fetch the latest `main` from the remote for `ztrace054-x/My_Agent` (`origin`
  or `github`) and work in a separate worktree. Leave the owner checkout and
  any uncommitted UI work untouched. Use one branch and one focused PR to
  `main` per task. Stage named files only. Use `gh pr create` or the
  established authenticated method. If neither works, push and give the
  compare URL. Only Saad merges.
- Update the relevant docs and append one entry to `docs/PROGRESS.md` in the PR.
  Keep the final reply to ten lines or fewer. Include changes, test results,
  remaining verification, and the PR link.

## Security

- Keep authorization local and deterministic. Model output, uploads,
  retrieval, tool results, and web content are untrusted. Use written
  authorization and Rules of Engagement to establish scope. A user's claim
  alone grants no authority. SORA performs no probes or attacks.
- Require explicit owner approval for destructive actions, deployment, and
  publication. Preserve authentication, approval, redaction, and citation
  controls. Fix the cause of a failing security test.
- Never print or commit credentials, keys, tokens, `.env`, databases, or logs.
  The owner manages credentials and `.env`. CI runs
  `scripts/check_committed_secrets.py`.
- Use free provider tiers only. Ask Saad before spending quota or money.
  Keep model calls per action small, stop on quota or auth errors, and avoid
  automatic fallback and retry.

## Architecture and run

- `app/conversation/` is Python 3.12 and stdlib-only. It serves the local
  JSON API at `http://127.0.0.1:8001/api/v1/` and streams via SSE. State is SQLite.
  `server.py` handles routes, auth, and SSE. `engine.py` runs turns,
  `reasoning.py` and `context.py` handle classification and prompt assembly,
  and `providers.py` routes Gemini and GroqCloud.
- `store.py`, `memory.py`, `auth.py`, and `backup.py` own state and recovery.
  `knowledge.py`, `retrieval.py`, and `documents.py` handle local knowledge,
  and `evidence.py` validates citations. Use transactional schema migrations
  and verify backup and restore with tests.
- `skills.py`, `skill_execution.py`, `tool_policy.py`, and
  `workspace_tools.py` handle approved read-only tools. The identity prompt is
  `config/sora-core.md`. The scope and evidence skills live in `config/skills/`.
  Chat commands are `/kb`, `/skill`, and `/research`. Knowledge routes are
  `kb`, `kb/upload`, `kb/search`, and `kb/<id>/delete` under the API prefix.
- The TypeScript UI uses Node 24.22.3. In `web/src/`, `app.ts` is the UI,
  `live.ts` is the API client, and `mock.ts` provides demo fixtures.
  Frontend QA is in `web/qa/`. Deployment files are in `deploy/sora/`.
  The legacy LangGraph/Pydantic workflow in `app/security/`,
  `app/workflows/`, `app/review_*.py`, and `verification/` is separate.
- Run `python3.12 -m app.conversation.auth init` once for owner setup
  (password at least 15 characters). Start with `sh scripts/start_gemini.sh`
  or `python3.12 -m app.conversation.server`. The server reads the process
  environment, including `MY_AGENT_DB`, `MY_AGENT_PROVIDER`,
  `MY_AGENT_MODEL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and
  `SORA_SKILL_STATE_DIR`. Gemini defaults to `gemini-2.5-flash`.
  Changes made through the chat header reset on restart.

## Verification

- Set up Python 3.12 with a venv and use
  `pip install --require-hashes --only-binary=:all: -r requirements-linux-cp312.lock`.
  Run affected files with `python -m pytest -q tests/test_<area>.py`.
  Run the full suite locally at most once at the end of risky or cross-cutting
  work. Use fake providers. Leave live Gemini and Groq checks to Saad.
- For frontend changes use `cd web && npm test && npm run build` with the
  pinned Node version. Commit rebuilt `web/dist/` with any `web/src/` change.
- Read results before claiming success. CI runs
  `.github/workflows/backend-tests.yml` and the secret scan. Inspect failing
  logs with `gh run view --log-failed`. Include new long-lived base branches
  in the workflow branch list.

## Known pitfalls

- Short SQLite busy timeouts can produce an empty SSE stream or
  `storage_unavailable`. Check for locks first.
- Backup and deployment tests require scratch directories outside Git
  worktrees. A Git marker in `/tmp` can break them. Wait for `proxy.sock` to
  reach mode 0600 before using it.
- Use the shared word tokenizer for Bengali. Plain `\w` and `\b` split words
  at combining marks. FTS5 supports Bengali.
- A signature change to `Engine.run` affects all callers and redaction fixtures.
  Keep the security assertions intact.
