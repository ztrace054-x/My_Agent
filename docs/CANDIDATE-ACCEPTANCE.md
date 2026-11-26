# Phase 08A checkpoint recovery candidate · 23 November 2026

**Disposition: BLOCKED on deployment acceptance.** This candidate supersedes the earlier WIP result for the local checks below. Phase 09 and Phase 10 were gated on acceptance and have not been delivered.

| Gate | Result | Evidence or limitation |
|---|---|---|
| Supplied archive | PASS | 75 unique archive entries: 73 payload files, `MANIFEST.json`, and `SHA256SUMS.txt`. Safe relative paths, no duplicate entries or symlinks, and valid CRCs. All 73 payload digests, 74 root checksum entries, and 15 verification checksum entries pass. |
| Supplied patch | PASS, content round trip | Reverse preflight/application and forward preflight/application succeeded against the candidate snapshot; the resulting file tree was byte-identical. `git apply --whitespace=error --check` passed. The ZIP metadata records both declared executable scripts as mode 100755. This does not authenticate or independently prove applicability to the operator's local Git base. |
| Base identity and upstream source completeness | BLOCKED | No Git objects accompanied the snapshot. Internal source inventory verified, upstream historical completeness unknown. |
| Baseline pytest | PASS with one skip | 127 passed, one listener skip (EPERM). |
| Current pytest, clean locked environment | REPORTED PASS, not reproduced here | Candidate report records 133 passed and one listener skip (EPERM). The independent audit runtime here is CPython 3.13.5 and lacks `langgraph`, so full-suite collection could not be reproduced. |
| Statement coverage | PASS, measured | 83% aggregate in app, 91% checkpoint, 57% service, 31% client. Subprocess execution is not included. |
| Dependency resolution | PASS for CPython 3.12 Linux x86_64 | 42 pinned wheels with SHA-256, fresh installation using --no-index --require-hashes and pip check. This verifies the tested artifacts and dependency metadata. Vulnerability advisory scan and other platforms are unverified. |
| Compilation and static checks | PASS | compileall; Ruff E9,F63,F7,F82; mypy --explicit-package-bases app (17 sources, default checking, including untyped-function limitations). |
| Broader Ruff profile | FAIL | See static-checks.txt for the rules and counts. The narrower correctness profile above passed. |
| Independent audit tests | PASS, partial | 33 passed and one skipped across `test_checkpoint_lock.py` and `test_durable_review.py`; `test_kernel_identity` separately passed under a non-root account. This is not the four-account deployment matrix. |
| Four-account Parrot matrix | NOT RUN | All 24 IDs in verification/PHASE08_SECURITY_TEST_MATRIX.md. No genuine four-account Parrot run has been supplied. |
| Initial enrollment interrupted | BLOCKED for automatic recovery | A missing or partial enrollment has no trusted starting pin. Preserve artifacts; a fresh fixture or independently verified backup is required. |
| Reproducible archive | PASS | Fixed order, timestamp, Unix modes and stored bytes. Two independent builds compared byte for byte. To repeat, run python verification/build_candidate.py /absolute/new-output.zip from an extracted candidate. |

## Findings and remaining work

The audit found that the original deployment harness marked K1 after an integrity helper without executing the matrix-required `test_kernel_identity`. This audited revision corrects K1 to run that test as the dedicated non-root service identity, and strengthens the test to assert the kernel-reported PID, UID and GID. The corrected test passes in a non-root Linux process in the independent audit environment. The full 24-case host matrix remains NOT RUN.


The supplied 19-row matrix includes 17 confirmed and two partial findings. Its original dispositions are historical. For this candidate F-05 has local crash-recovery evidence for newly journaled events. F-13 has optional idempotency for authenticated submissions. Existing callers must opt in for retry protection. F-19 remains open. F-01 has local regression coverage for disjoint roles but requires confirmation on real account boundaries. F-04, F-06–F-11 and F-18 retain their host-dependent checks. F-14's masking rules reduce common credential exposure and cannot establish that arbitrary evidence is secret-free. F-02, F-03 and F-15–F-17 retain the documented account, local trust, UID-reuse and clock assumptions. F-12 retains the review window. No remaining risk was accepted on the operator's behalf.

Use a verified source checkout, a fresh fixture, and verification/run_parrot_acceptance.sh. Review its 24-case JSON and the skip record before changing the release disposition. Interrupted WIP writes without a corresponding intent and real power-loss behavior still require separate investigation. The local tests cover protocol decisions using process exits and exceptions.

## Change control

Recommended branch `security/08a-checkpoint-recovery`. Proposed commit `Recover pinned audit mutations and deduplicate retried submissions`. The companion patch is relative to the uploaded WIP, not the declared historical commit. No Git history is manufactured. New recovery and install instructions are in ADR-002-CHECKPOINT-INTENT.md and OPERATIONS_BN.md. Older project-context, verification and release notes remain available as historical records.
