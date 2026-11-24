# Phase 08A independent findings

Current 08A recovery candidate: see [acceptance results](CANDIDATE-ACCEPTANCE.md) and [recovery protocol](ADR-002-CHECKPOINT-INTENT.md). Earlier results below describe the supplied WIP.

Static review of the matching source export and verification package. Severity is calibrated for the configured local trust boundary. Runtime observations are tracked separately.

| Finding | Determination | Source and effect | Planned control and regression |
| --- | --- | --- | --- |
| F-01 High | Confirmed | `app/workflows/durable_review.py:25–35,68–70,108–111`. An overlapping allowlist grants both roles and permits self-assignment. The original restart fixture uses one UID for both roles. | Reject overlap and the service UID at startup and reload. Require distinct principals at assignment and decision. |
| F-02 Medium | Confirmed | `app/review_client.py:28–37`, `app/workflows/durable_review.py:68–94`. A process under an assigned reviewer UID has the same authority as the interactive client. Kernel credentials authenticate an account. | Keep dedicated reviewer sessions. Defer human-presence proof to a separate design with independently protected credentials. |
| F-03 Medium | Confirmed | `app/security/audit.py:23,66–83`, `app/review_service.py:75`. A principal able to write both files controls both the ledger and its local checkpoint. | Keep same-host scope explicit. External anchoring requires an independent trust domain. |
| F-04 Medium | Confirmed | `app/workflows/durable_review.py:80–105,121–126`, `app/review_service.py:38–54`. Submission attribution, denials, expiry observations and draft events have no durable record. | Record authenticated UID and safe outcomes. Check log content for synthetic markers. |
| F-05 Medium | Confirmed | `app/security/checkpoint.py:101–105`, `app/security/audit.py:51–53`, `app/workflows/durable_review.py:120`. An interrupted commit can leave a checkpoint ahead and an unreferenced evidence file. | Write a recovery ADR. Preserve fail-closed behavior until recovery can distinguish crash from rollback and preserve the Phase 05 copy semantics. |
| F-06 Medium | Confirmed by source. Load impact requires runtime verification. | `app/workflows/durable_review.py:59–61,118–126`, `app/review_service.py:96–99`. Socket group access grants costly work before application authorization. Serial reads and unrestricted evidence retention affect availability. | Admit eligible peers early, bound workers, per-UID activity, and storage. Check ordinary progress at limits. |
| F-07 Medium | Confirmed | `verification/isolation.py:17–40`. Missing state can be mistaken for access denial. Leaf checks miss protected descendants and do not establish role permissions. | Require a service-owned inventory, verify Linux identities and expected errno, and run role checks on the live service. |
| F-08 Medium | Partially confirmed | `app/review_service.py:57–62,88–95`. Mode, group and ancestor checks are absent. Substitution depends on host directory ownership and permissions. | Pin trusted directory descriptors and verify the bound socket. Test unsafe path rejection. |
| F-09 Medium | Confirmed | `verification/preflight.sh:4–18`, `verification/lifecycle.py:19–37`. HEAD equality omits working tree state. PID and socket checks are independent. | Verify clean Git state and tie live listening socket, process identity and start time together. |
| F-10 Low | Confirmed | `app/review_client.py:13–19`. The client trusts its configured endpoint path. An untrusted endpoint can receive submitted evidence if the path trust boundary fails. | Provide service UID pinning in the client and require its use for acceptance. |
| F-11 Low | Confirmed | `app/review_service.py:91–101`. SIGTERM uses the default action. Cleanup also lacks an inode check. | Add orderly shutdown and match the original socket before unlinking. |
| F-12 Low | Confirmed behavior | `app/workflows/durable_review.py:71–73,95–105`. The existing 30-minute window covers approved draft retrieval. | Preserve the current expiry policy and document it. |
| F-13 Low | Confirmed for the socket API | `app/workflows/durable_review.py:118–127`. Each accepted submission receives a new operation ID. | Defer socket request idempotency to Phase 08B. The standalone Phase 07 request-ID feature is separate. |
| F-14 Low | Confirmed by pattern inspection | `app/security/redaction.py:7–14`. Common unlabelled or differently labelled credentials fall outside the rules. Plain password assignments already have a rule. | Add common labels and PEM and JWT masking. Keep pre-sanitization as an operational requirement. |
| F-15 Low | Confirmed | `app/__main__.py:93–106`. The legacy CLI uses self-reported review and can read piped input. It does not confer socket reviewer authority. | Preserve the offline workflow and define its separate trust boundary. |
| F-16 Info | Confirmed | `app/security/reviewer_auth.py:10–15`, `app/workflows/durable_review.py:25–35,68–70`. UID reuse inherits allowlist membership until revocation. | Revoke roles before recycling OS identities. Persisted principal epochs require separate design. |
| F-17 Info | Confirmed | `app/workflows/durable_review.py:23,71–73`. A wall-clock rollback into the review window can extend apparent validity. | Use a trusted host clock. Make persistent time semantics a separate design. |
| F-18 Info | Partially confirmed | `app/review_service.py:48–54`, `app/review_client.py:13–19`. The service returns a uniform denial. Transport failures already surface as exceptions. Internal reasons are not recorded safely. | Preserve the wire status and use safe server-side outcome codes. |
| F-19 Medium | Confirmed | `app/review_service.py:77–85`. Initialization writes a reservation before both storage artifacts exist. Interruption can leave a partially installed state. | Use a fresh directory after verified failed first enrollment. Never clear the reservation or repin existing history in place. See recovery ADR. |

The checkpoint lock protects cooperating writers. It does not confer integrity against an attacker with write access to both storage artifacts. Existing review records have no historical submitter identity. Recovery or migration cannot infer it.

## Staged disposition

| Findings | Disposition |
| --- | --- |
| F-01, F-04, F-14 | Implemented and covered by local regression tests. Cross-account ledger attribution remains a deployment check. |
| F-06 | Bounded admission, timeouts and quotas implemented. Local concurrency and quota tests passed. Host load behavior remains unverified. |
| F-07, F-08, F-09, F-11 | Verifier and endpoint changes implemented. Local trust-path and verification helper tests passed. Live Linux listener and account-group checks remain unverified. |
| F-10 | Service UID pinning implemented. The existing client API still supports calls without a configured pin. Deployments should configure the pin. |
| F-18 | Added safe server-side outcome categories and retained a uniform denial response. |
| F-05, F-19 | Open. Crash boundary tests confirm fail-closed behavior. The recovery ADR records the migration and trust blocker. |
| F-02, F-03, F-12, F-13, F-15–F-17 | Documented or deferred. The expiry policy and legacy standalone behavior are preserved. |

Of the 19 rows, 17 were statically confirmed and two were partially confirmed. The confirmed set consists of one high, eight medium, six low and two informational findings. No critical finding was identified in this review.
