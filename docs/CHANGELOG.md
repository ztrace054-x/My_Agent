# Changelog

Current 08A recovery candidate: see [acceptance results](CANDIDATE-ACCEPTANCE.md) and [recovery protocol](ADR-002-CHECKPOINT-INTENT.md). Earlier results below describe the supplied WIP.

## Phase 08A security hardening candidate

- Require distinct reviewer and submitter UIDs, exclude the service UID, validate roles at startup and reevaluate before ledger operations.
- Record authenticated submitter attribution and protected, bounded security metadata.
- Bound connection admission and deadlines, enforce per-user pending quotas and cap retained evidence.
- Validate trusted path ancestry, pin endpoint directories and record socket identity through orderly shutdown.
- Add client service-UID pinning and support more recognized credential patterns.
- Add deployment verification and automated regression coverage.
- Preserve Phase 05 fail-closed checkpoint behavior. Automatic recovery and deployment acceptance are pending.
## Phase 08A audit correction

- Corrected the deployment K1 case to execute `test_kernel_identity` as the non-root service identity.
- Extended the kernel credential test to verify PID, effective UID and effective GID from `SO_PEERCRED`.
- Corrected archive/checksum inventory figures in the candidate acceptance record.
- Four-account Parrot acceptance remains NOT RUN and the release remains NOT ACCEPTED.
