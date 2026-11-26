# Phase 08A RC3 independent review · 24 November 2026

**Release decision: NOT ACCEPTED.** RC3 is an acceptance-harness correction candidate. All 24 Parrot host cases remain NOT RUN. Phase 09 has not started.

## Input integrity

The RC2 Library archive `MY_AGENT_PHASE08A_RC2.zip` was independently materialized and checked against its detached SHA-256. The digest matched exactly:

`232b88dbc7f01142ed390fbb511c7f22d0cc4b9770f334d4845d730957635eab`

The archive passed ZIP CRC validation. The original RC2 archive and detached checksum were not modified. RC3 changes were made in a separate working copy.

## Confirmed RC2 defect

R6 in `verification/acceptance.py` temporarily set `reviewers` to the original reviewer UID plus the original submitter UID, removed all submitters, then attempted preview as the original submitter. The service denied this request because the actor was the submitter of the operation. That denial did not test a distinct second reviewer, despite the matrix objective. The resulting R6 PASS was therefore a false PASS.

## RC3 correction

- R6 now adds the distinct outsider UID to the reviewer allowlist only in the disposable test fixture while preserving the original submitter list.
- The alternate reviewer runs as that distinct UID through `setpriv`, with its primary GID and the socket GID set only for that child process. The capability bounding, inheritable and ambient sets are cleared and `no_new_privs` is enabled. No `/etc/passwd`, `/etc/group`, account or persistent membership change is made.
- The test first checks the child process UID/GID/group set, then requires the service to return `blocked` for the unassigned review operation, and finally requires a service-side security-event record showing the alternate UID, preview action, exact operation ID and denied outcome.
- The original `access.json` is restored in a `finally` block, including on failure.
- K2 now checks exact server-side security-event tuples for the submitter's accepted submission and denied preview, the assigned reviewer's preview/approval/draft, the alternate reviewer's denial, the service UID's admission denial and the unlisted submitter's admission denial.
- The new identity-evidence reader opens the service log with `O_NOFOLLOW` and validates regular-file type, service ownership, mode 0600, single link and a 512 KiB bound.
- Host preflight now requires `setpriv`.

## Verification performed in this audit container

| Check | Result | Limitation |
|---|---|---|
| RC2 detached SHA-256 | PASS | Exact digest matched |
| RC2 ZIP CRC | PASS | No corrupt members |
| New focused R6/K2 regression tests | 7 passed | CPython 3.13.5; standard local runtime, not locked target |
| Process-local `setpriv` probe | PASS | Tested child UID/GID and temporary supplementary group in the audit container |
| Python compileall | PASS | CPython 3.13.5 |
| Shell syntax | PASS | `preflight.sh` and `run_parrot_acceptance.sh` |
| Full CPython 3.12.14 locked suite | NOT RUN | This audit container has CPython 3.13.5 only; no 3.12.14 interpreter or compatible locked runtime was available |
| Ruff / mypy | NOT RUN | Tools unavailable in the audit container |
| 24-case Parrot host acceptance | NOT RUN | Must be run on the user's Parrot host |

The RC2 report's `155 passed, 1 skipped` and the separately supplied `156 passed, 0 skipped` are not interchangeable. The RC2 evidence attributes its skip to a sandbox EPERM listener restriction. A different environment may permit that test. The discrepancy must be settled by the RC3 locked suite on the target host; this audit does not claim that run.

## Historical compatibility difference

The old baseline test `test_interrupted_checkpoint_update[True]` expects verification to reject after the checkpoint publish call has written the new pin. RC2's ADR-002 recovery-intent protocol deliberately makes this state recoverable when the matching intent, database identity and old ledger are valid. The baseline expectation is therefore obsolete for the new protocol, not a reason to weaken the current regression. Preserve the baseline failure evidence and record this as an intentional compatibility change in the release decision.

## Remaining release gates

1. Run the full locked CPython 3.12.14 suite from a clean RC3 checkout and reconcile all test counts.
2. Run Ruff and mypy with the declared project configuration, or record why unavailable.
3. Run the complete 24-case acceptance on Parrot with the four existing accounts. The R6 temporary group grant is process-local only.
4. Require all 24 exact IDs to be PASS, no skips or BLOCKED outcomes, the RC3 source identity to match, and the compatibility disposition to be recorded.
5. Only then may the release be considered accepted. Phase 09 remains gated.

This Phase 08A package remains an offline review workflow. It does not yet include an LLM provider, scanner, target connector or remote execution capability. RC3 acceptance is not the same as completion of the full AI Agent roadmap.
