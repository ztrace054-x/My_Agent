# Phase 08A acceptance report

Current 08A recovery candidate: see [acceptance results](CANDIDATE-ACCEPTANCE.md) and [recovery protocol](ADR-002-CHECKPOINT-INTENT.md). Earlier results below describe the supplied WIP.

**Status · NOT ACCEPTED**

The actual four-account Parrot Linux run has not been performed. The candidate audit identified and corrected a K1 harness omission: the deployment harness now executes the kernel identity test under the non-root service account. The corrected test has passed separately in a non-root Linux process, but the full host matrix remains NOT RUN. Work Mode permits the same-process Unix socket-pair credential tests, but refused Unix listener creation with EPERM. Its process had no effective capabilities and `NoNewPrivs=1`. No Linux account or group changes were made.

The full per-case expectations appear in `verification/PHASE08_SECURITY_TEST_MATRIX.md`. All entries in the deployment matrix are **NOT RUN**. Unit and local regression results are tracked in the security test report.

| Cases | Deployment status |
| --- | --- |
| A1, A2 | NOT RUN |
| F1, F2, F3 | NOT RUN |
| K1, K2 | NOT RUN |
| R1–R9 | NOT RUN |
| I1–I4 | NOT RUN |
| L1–L4 | NOT RUN |

The independent checkpoint/SQLite recovery design and Parrot acceptance remain release blockers. The runbook specifies the genuine four-account procedure.


## RC3 addendum · 24 November 2026

The RC2 R6 acceptance logic was independently inspected and found to test the original submitter after temporarily adding that same UID to the reviewer list. Because the service correctly forbids a submitter from reviewing their own operation, that test did not establish second-reviewer isolation. RC3 replaces it with a distinct alternate reviewer UID and requires an exact server-side peer-identity audit record. K2 also now validates the service-observed UID/action/outcome evidence across the relevant real sessions.

This is a correction to the acceptance harness, not a change to the review-service authorization policy. The 24-case Parrot matrix remains NOT RUN, so the release remains NOT ACCEPTED. See `RC3-REVIEW.md` for exact checks and limitations.
