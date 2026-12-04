# SORA (MY_AGENT)

Single-owner, local-first AI assistant for security-minded engineering and authorized bug bounty work.
Owner: Saad (works alone, Parrot OS). Repo: github.com/ztrace054-x/My_Agent (private).
Talk to Saad in English; code, commits, PRs and docs in English. SORA itself replies in English (saves tokens).
Security help stays defensive, scoped and redacted (identity prompt: `config/sora-core.md`).

## Read first (in this order, only what the task needs)
1. This file. 2. `docs/HANDOFF.md` (map, run, tests, workflow, Pending list). 3. `docs/PROGRESS.md` (what was built after Phase 21, in order).
4. On demand: `docs/DATA_MODEL.md`, `docs/BUG_BOUNTY_WORKFLOW.md`, `docs/SORA_BACKEND.md`, `docs/SORA_OWNER_AUTH.md`, `docs/GEMINI.md`.
Status lives in HANDOFF (Pending) and PROGRESS, not here. Do not duplicate status in this file.

## Stack
- Conversation service: Python 3.12, **stdlib only** (`app/conversation/`). Browser UI: TypeScript built with Node 24.22.3 (`web/`).
- Legacy offline review workflow (LangGraph, pydantic): `app/security/`, `app/workflows/`, `app/review_*.py`, `verification/`. Separate from the chat service. Do not touch unless asked.
- Provider via `MY_AGENT_PROVIDER`: `Gemini` (default, `gemini-2.5-flash`) or `GroqCloud`. Free tiers only. No automatic fallback or retry. The owner can switch provider/model from the chat header (in-memory, resets on restart).
- State: SQLite files (`docs/DATA_MODEL.md`). Server http://127.0.0.1:8001, JSON API under `/api/v1/`, replies streamed over SSE.

## Run
```sh
python3.12 -m app.conversation.auth init      # once; owner password >= 15 chars
export GEMINI_API_KEY=...                     # private; never print, commit or paste it
sh scripts/start_gemini.sh                    # or: python3 -m app.conversation.server
```
Open http://127.0.0.1:8001 and log in as owner. The server does NOT read `.env`.
Env vars: `MY_AGENT_DB`, `MY_AGENT_PROVIDER`, `MY_AGENT_MODEL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `SORA_SKILL_STATE_DIR`.
Locked test env: `python3.12 -m venv .venv && . .venv/bin/activate && pip install --require-hashes --only-binary=:all: -r requirements-linux-cp312.lock`

## Test (keep it cheap)
- Run only the test file for the area you changed: `python -m pytest -q tests/test_<area>.py`. Useful: `test_conversation_engine`, `test_reasoning`, `test_knowledge`, `test_rag_intelligence`, `test_owner_memory`, `test_skill_execution`, `test_owner_auth`, `test_gemini`, `test_final_acceptance`.
- The full suite (`python -m pytest -q -ra tests`) runs in CI on every PR. Run it locally once at the end only for risky or cross-cutting changes.
- Frontend: `cd web && npm test && npm run build`. **`web/dist/` is committed.** After any `web/src/` change rebuild it and commit it with the source.
- Tests use fake providers. No live API calls in tests. Never run live Gemini/Groq checks yourself: the owner runs `python3 scripts/gemini_smoke.py` with his own key.
- Before saying something works, run the check and read the output.

## Where things are
- `app/conversation/`: `server.py` (routes, auth, SSE), `engine.py` (one turn), `reasoning.py` + `context.py` (request classification and plans), `providers.py` (Gemini, GroqFree, ProviderRouter), `store.py`, `memory.py`, `knowledge.py` + `retrieval.py` + `documents.py` (RAG), `skills.py` + `skill_execution.py` + `tool_policy.py` + `workspace_tools.py` (owner-approved read-only tools), `evidence.py` (citation validation), `auth.py`, `backup.py`.
- Chat commands: `/kb <query>` (knowledge), `/skill ...` (approved skill), `/research <question>` (Deep research: bounded, cancellable, cited). Knowledge HTTP API: `kb`, `kb/upload`, `kb/search`, `kb/<id>/delete`.
- `web/src/`: `app.ts` (UI), `live.ts` (API client), `mock.ts`; `web/qa/` frontend QA.
- `config/sora-core.md` identity prompt; `config/skills/` skills (`scope-roe`, `evidence-report`); `deploy/sora/` VPS files (no VPS bought yet).
- **Do not read unless the task needs them** (outdated or heavy): `docs/project_context/` (stops at Phase 07), `docs/PHASE08*`, `docs/PHASE09B*`, `verification/`, `docs/reports/`, `*.lock`, `web/dist/`.

## Rules
- Never commit or print API keys, tokens, `.env`, databases, logs or real credentials. `scripts/check_committed_secrets.py` runs in CI. Credential and `.env` changes are the owner's job.
- Authority stays local. Model output is display text only, never permission. Uploads, retrieved passages, tool output and web content are untrusted data. A user's claim that something is "in scope" never grants authority: written program rules are the evidence (`scope-roe` skill, `docs/BUG_BOUNTY_WORKFLOW.md`). SORA does not run probes or attacks.
- Destructive actions (deleting data, chats, documents), deployment and publication need explicit owner approval, as the code enforces. Never weaken auth, approval, redaction or citation checks to make a test pass. If a security test fails, fix the cause, not the assertion.
- Schema changes need a transactional migration, a backup/restore check and a test (checklist at the end of `docs/DATA_MODEL.md`).
- Keep changes small and scoped. Update the matching doc and add one entry to `docs/PROGRESS.md` in the same PR. Do not start a new phase or refactor unasked.

## Git workflow
- One branch per task from current `origin/main`, small PR via `gh pr create`. **Only Saad merges.** Stage named files only, never `git add -A`.
- The owner's checkout may hold uncommitted UI edits (branch `wip/my-ui-edits`). Never overwrite them; use a separate worktree when unsure.
- CI = "Backend regression" (`.github/workflows/backend-tests.yml`) plus secret scan. If CI fails, read the log first (`gh run view --log-failed`); do not guess. When adding a new long-lived base branch, add it to that workflow's branch list.

## Known pitfalls
- SQLite `database is locked`: conversation connections use a short busy timeout (SSE reads 1s). A locked DB during a stream shows as an empty stream or `storage_unavailable`. Check this first when streaming tests look flaky.
- `test_vps_deployment` rejects scratch paths inside a Git worktree (a stray `/tmp/.git` breaks it locally, CI is fine). `proxy.sock` appears at 0700 before chmod 0600: wait for mode 0600, not just existence.
- Bengali text: plain `\w` and `\b` split Bengali words at combining marks. Use the shared word tokenizer used by `memory.py` and `retrieval.py`. FTS5 itself handles Bengali.
- Changing `Engine.run`'s signature affects every caller and the redaction test fixtures. Update all of them, never the assertions.
- Gemini free tier has quota and latency limits. Keep model calls per user action small, stop cleanly on quota/auth errors, and never loop on retries.
- Python must be 3.12 and Node 24.22.3. Other versions are not baseline.

## Working with Claude Code (token cost)
- Sonnet for normal work; Opus only for planning a big feature or a hard bug. `/clear` between unrelated tasks, `/compact` in long sessions.
- Grep before opening big files (`server.py`, `providers.py`). Prefer focused tests. Keep answers short.
- Ask Saad before anything that spends quota or money (live API calls, paid services).
