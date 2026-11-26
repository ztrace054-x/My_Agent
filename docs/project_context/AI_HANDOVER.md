# MY_AGENT AI handover

Read this file first. Then inspect the source, read the linked documents and run `git status --short` and `git remote -v` in the current checkout. Confirm the workspace path before editing. Inspect existing files before overwriting them. Never assume unfinished features exist or claim tests passed without executing them. Never skip phases or start a new phase without explicit authorization.

## Project and environment

MY_AGENT is a modular local defensive inventory-review assistant. It turns user-supplied observations into human-approved draft reports. The canonical directory is `/home/saad/Documents/ChatGPT/My)agen 2`. The owner confirmed VSCodium and Work Mode use that physical directory. The intended environment is Parrot Security Linux with VSCodium. The canonical virtual environment was verified on Python 3.13.5.

## Implementation

The Python CLI in [app/__main__.py](../../app/__main__.py) loads local scope and submission JSON. The core loads bounded JSON and defines typed state. The security module checks exact asset IDs. The LangGraph workflow checks scope, interrupts for a human decision and resumes to render a plain-text draft only after valid approval. The modules layer renders the report, and providers is a placeholder. Checkpoints and self-reported decisions are held in memory. See [Architecture](ARCHITECTURE.md) for module and test details.

## Current phase and blockers

Phase 02 local sample verification is complete. The canonical environment has Python 3.13.5, pip 25.1.1, LangGraph 1.2.24, pytest 9.2.0, Pydantic 2.14.4 and python-dotenv 1.2.4. The final audit independently ran pip check, imports, compilation of eight files, eight passing pytest cases and seven passing CLI scenarios. Phase 02.1 adds strict JSON validation, best-effort evidence redaction before checkpoints and outputs, structured CLI errors and guarded approval resumes. The complete suite passed 24 tests. Reviewer identity is self-reported and approvals are process-local.  Phase 03 local Scope Intelligence is implemented and verified with 48 passing tests.

## Boundaries and next actions

Limit work to authorized local defensive review. Reject invalid scope and out-of-scope assets before review. Require an explicit human decision before generating a draft. Treat submitted observations as unverified. Keep keys, credentials, sensitive evidence and raw logs out of tracked files. Keep tracing disabled for local evidence handling. Leave exploit development and autonomous offensive workflows outside the project.

Use sanitized evidence and keep tracing disabled for local runs. Scope v1 uses exact local IDs and gives exclusions precedence. Read the roadmap before proposing further changes.

## Project records

- [Developer README](../../README.md)
- [Project overview](PROJECT_OVERVIEW.md)
- [Current status](CURRENT_STATUS.md)
- [Architecture](ARCHITECTURE.md)
- [Development log](DEVELOPMENT_LOG.md)
- [Decisions](DECISIONS.md)
- [Roadmap](ROADMAP.md)

Before closing any authorized change, update architecture, dependencies, features, security controls and test status in the relevant records. Append dated facts to the log, keep status concise, and refresh this standalone handover whenever a startup fact changes.

## Git and backup status

Local Git on main has the Phase 01–03 commits and a matching cached origin/main. Phase 04 changes remain local.

Use a terminal with write access to the canonical project's Git metadata. Confirm the repository-local author name and email, stage only reviewed paths, and run `git diff --cached --check` and a staged secret review before committing. Keep the untracked file named `tatus --short` outside the commit. Verify origin and the private destination before a normal push, then compare local and remote main commit hashes.

## Phase 04 · Approval audit

The CLI enables a local SQLite audit with transactional approval recording. Verify using `--verify-audit`. See the README for recovery. The local HEAD and cached origin/main matched at e91d7aa when Phase 04 began.

Phase 04 finalization checks passed (56 tests, 14 compiled files, clean pip check and CLI audit checks). Publication remains blocked by read-only Git metadata. See DEVELOPMENT_LOG.md for recovery limitations and verified remote hash.

## Phase 05 · Local audit checkpoints and recovery

Use the README Phase 05 commands. Pass the same protected checkpoint on every invocation. An omitted checkpoint selects the legacy Phase 04 mode. Checkpoint enrollment assumes a previously trusted database. Missing or divergent files in checkpoint mode block use. See ARCHITECTURE.md for the crash boundary.

Keep the checkpoint sibling lock file in place and use the same canonical checkpoint path for all copies. Stop writes to the old database before switching to a verified recovered copy. The lock provides local coordination across cooperating processes only.

## Phase 06 · Durable authenticated review

Phase 05 is backed up at b2155e18317570b6c5c18f20be9e9a2023fdf18f. The legacy graph still holds pending state in memory and persists self-reported decisions. Phase 06 is a separate service. See README for account setup and deployment validation.

## Latest handover · 2026-11-22 (Asia/Dhaka)

Re-inspected actual source, tests, README and project-context documents. Local main HEAD matches b2155e18317570b6c5c18f20be9e9a2023fdf18f. The current uncommitted Phase 06 code passed 85 tests, with 2 kernel checks skipped for EPERM; 15 additional synthetic acceptance checks passed. Compilation (22 files), pip check and credential-pattern scan (36 files, zero matches) passed. No source fix was demonstrated or made.

The host refuses sudo under no-new-privileges; no temporary identities were created. SO_PEERCRED and Unix bind are blocked. Complete real isolated service/reviewer/submitter UID/GID acceptance on a permitting Linux host before claiming Phase 06 complete. Verify 2750/0660, outside-group denial, authenticated approval, submitter/revocation denial, direct state-file read/write denial, restart before/after approval, replay rejection and draft retrieval. Use only fresh temporary identities/state and synthetic evidence; stop on setup/kernel failure. Preserve production state and tatus --short. User requested no staging, commit or push; previous publication guidance is not authorization.

## Phase 07 · Offline inventory review

Base snapshot metadata identifies main at `db170022722698b42d940872e52b523ad3d16203`. Phase 07 adds opt-in `python -m app --phase07` and reuses the review graph, audit ledger, and optional Phase 05 checkpoint adapter. Pending Phase 07 CLI review remains process-local. Phase 06 continues as a separate authenticated service. Remaining acceptance work is a distinct-account deployment test on the target Linux host.
