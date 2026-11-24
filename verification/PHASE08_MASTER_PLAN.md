# Phase 08 master plan

Baseline is the Git archive comment in BASE_COMMIT.txt, matched to the supplied Parrot terminal output for local HEAD and origin/main. Direct GitHub access required authentication. The archive passed CRC verification. Source and project tests were inspected. No project tests or Parrot acceptance cases were executed here.

1. Verify package checksums and run preflight on Parrot.
2. Identify existing service, reviewer, submitter and outside-group accounts. Obtain explicit approval before creating accounts or changing membership.
3. Use a fresh synthetic state and socket directory. Run the isolation, authorization and lifecycle matrix. Record actual statuses and operation IDs.
4. Review findings and obtain approval of the Phase 08B architecture before implementation. Run full regression and repeat relevant Parrot checks after any changes.

## Baseline findings

- app/review_service.py checks ownership and rejects group/other permissions on private state and group/other write on the socket directory. Exact modes, owning group and parent traversal require deployment verification.
- app/security/reviewer_auth.py unpacks PID, UID and GID from SO_PEERCRED. Only UID reaches authorization. A shared account only establishes account identity.
- app/workflows/durable_review.py checks current allowlists, assigned reviewer, expiry, evidence digest, scope digest, decision binding and audit checkpoint. The socket request rejects extra fields. The UID lists are validated independently, so overlap and service UID exclusion must be checked in deployment.
- Every valid submit creates a fresh operation ID. Decision replay protection does not provide submit idempotency. Expiry applies even to approved draft retrieval.
- app/workflows/review.py uses InMemorySaver and records self_reported reviewer identity in standalone mode. The structured observation is built from normalized evidence and a deterministic inventory provider.
- tests/test_durable_review.py covers restart, replay, invalid decisions, concurrent decisions, kernel identity, malformed JSON and corrupt ledger. Its service restart case is not four-account deployment acceptance.
