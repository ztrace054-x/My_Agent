# Phase 08A security hardening candidate

Current 08A recovery candidate: see [acceptance results](CANDIDATE-ACCEPTANCE.md) and [recovery protocol](ADR-002-CHECKPOINT-INTENT.md). Earlier results below describe the supplied WIP.

**NOT ACCEPTED** for deployment. This reproducible source package is prepared for review. The declared base is `8b7f0ab37fdfff9a637d63d9b8c3ffa94a371eef`. The matching source export contains no Git objects.

The hardened socket service requires `--socket-gid`, a service-owned `0700` state directory, a service-owned `2750` endpoint directory and non-writable trusted ancestry. The standard client supports `--service-uid` for peer pinning. Historical requests without authenticated submitter attribution remain in the ledger. Resubmit work that still requires a decision or draft.

See the security test report for actual verification and the acceptance report for outstanding cases. The checkpoint mismatch remains fail-closed. Recovery code and same-host independent anchoring were deferred. Host load, real account separation and restart with the hardened listener still require Parrot verification.


## RC3 acceptance-harness correction · 24 November 2026

RC3 corrects a false PASS in R6: the alternate reviewer is now a distinct UID, temporarily allowlisted only in the disposable fixture, and launched with the socket GID in one process-local `setpriv` child. All capabilities are dropped and `no_new_privs` is set; no persistent account or group membership is changed. The service audit log must record the alternate UID and the denied preview. K2 now checks exact UID/action/operation/outcome records for the submitter, assigned reviewer, alternate reviewer, service UID and unlisted group member.

**RC3 remains NOT ACCEPTED.** The full CPython 3.12.14 locked suite and all 24 real Parrot host cases still require execution. See [RC3 review](RC3-REVIEW.md).
