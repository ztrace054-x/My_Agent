# AGENTS.md (Codex)

This repo is SORA (MY_AGENT). Follow `CLAUDE.md` for stack, commands, tests, layout, rules and pitfalls. Read `docs/HANDOFF.md` and `docs/PROGRESS.md` for status. Do not read the whole repo; open only what the task needs.

## How to work
- Do all work in a separate git worktree from the latest main (use the remote that points to ztrace054-x/My_Agent, `github` or `origin`). The owner's checkout may have uncommitted `web/` edits: never touch them.
- Decide small ambiguities yourself with the safest option and note the assumption in your final answer. Stop and ask only for: deleting data, anything touching secrets/`.env`, or a change clearly outside the task.
- Stage only the files you changed. Never `git add -A`. Never print keys, tokens or `.env` values. Never merge; only the owner merges.
- Run only the tests affected by the change. Run the full suite at most once at the end, only if the change is cross-cutting. No live API calls, no stress loops.
- Rebuild `web/dist/` after any `web/src/` change (it is committed).
- One task = one branch = one PR to `main`. If `gh` is not authenticated, use the same method that opened earlier PRs; if none works, push the branch and print the compare URL. Do not spend time on authentication.
- In the same PR, update the matching doc and append one entry to `docs/PROGRESS.md`.

## Final answer format (max 10 lines)
What changed; tests run and results; what remains unverified (especially anything that needs a browser); PR link.
