# ADR · Authenticated offline inventory review

Status: proposed. Implementation depends on Phase 08A results and architecture approval.

## Decision

Extract the existing offline assessment preparation for reuse. An opt-in submitter adapter sends the sanitized result to Phase 06 over its local Unix socket. Keep the standalone Phase 07 entry point for its existing local demo. Produce authenticated drafts through the service after reviewer approval.

## Contract and trust boundaries

Keep the Phase 06 fields asset_id, observation and reviewer_uid. reviewer_uid designates the assignee. The kernel peer UID supplies the actor identity. The observation contains an explicitly unverified offline inventory assessment. Treat every request field as untrusted at the server. Phase 06 revalidates current scope, authorization, redaction and evidence size. The adapter never writes ledger, checkpoint, policy or access files.

## Idempotency and compatibility

The existing submit schema lacks request identity. Propose an explicit opt-in protocol version with a stable caller-provided submission identifier. Store the mapping from authenticated submitter UID and identifier to operation ID and validated payload digest in a durable authenticated ledger transaction. Test equal retries, conflicting reuse, concurrent retries and lost responses after commit. Validate the publication and crash ordering of evidence, ledger and checkpoint before approving this design. Existing request shapes retain their current semantics. Do not automatically retry legacy submit after an ambiguous response.

## Approval, recovery and errors

Only the assigned still-allowlisted peer can preview and decide. Bind approval to the operation, policy, evidence, expiry and reviewer through the existing service checks. Only the service generates the authenticated draft. Retain the existing expiry and checkpoint fail-closed behavior. Have clients distinguish transport failure from a blocked response. Test old and new clients, server restart before and after approval, changed policy, revocation, missing evidence and ambiguous responses. Recover only from verified matching snapshots under the existing recovery procedure.
