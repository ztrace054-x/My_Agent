# Phase 08A security test matrix

Use fresh synthetic fixtures and real non-root sessions. Record PASS, FAIL or NOT RUN for each case. Run the expiry case separately from the restart case because the review window is 30 minutes.

| ID | Verification | Expected evidence |
| --- | --- | --- |
| A1 | Resolve four accounts and enumerate effective groups in fresh sessions | Four distinct nonzero UIDs, reviewer and submitter in socket group, outsider absent |
| A2 | Inspect service-owned access.json as service | Only intended role UIDs, no overlap, service and outsider excluded |
| F1 | Inspect state, socket parent, socket and all ancestors | State 0700, socket parent 2750 with designated group, socket 0660, no unintended writable ancestors |
| F2 | Run isolation.py as each client for protected paths | No read/write/traverse on private state, no socket-parent write, no source or venv write |
| F3 | Check repository and venv including writable ancestors, ACLs and symlink targets | No client can modify contents or replace protected path components |
| K1 | Run test_kernel_identity and inspect reviewer_auth.py | Kernel PID/UID/GID consumed by credential reader, UID used for authorization |
| K2 | Match real role session IDs to observed service outcomes | Service security log records the exact kernel peer UID, action, operation and outcome for submitter, assigned reviewer, alternate reviewer, service UID and unlisted group member |
| R1 | Submit authorized in-scope fixture | Pending, operation ID returned |
| R2 | Submitter attempts preview, decision and draft | Blocked |
| R3 | Assigned reviewer previews, checks binding, approves and requests draft | Pending then approved then drafted |
| R4 | Separate operation receives rejection | Declined, draft blocked |
| R5 | Assigned reviewer drafts before approval | Blocked |
| R6 | Distinct second allowlisted reviewer attempts access to first reviewer's operation | Blocked at application authorization. The outsider account is temporarily allowlisted in the disposable fixture and receives the socket GID only in one setpriv child process; persistent account/group membership is unchanged |
| R7 | Service UID and unlisted group member use ordinary client | Blocked by application. Use a separate approved allowlist fixture for the group-member case |
| R8 | Outside-group client connects | OS denies connection |
| R9 | Malformed request, extra identity field and excluded asset | Blocked |
| I1 | Submit synthetic credential marker and oversized observation | Marker removed before storage, oversize blocked |
| I2 | Verify audit, checkpoint, request evidence digest and scope digest | Matching digests and verified head |
| I3 | Repeat decision, submit wrong binding and use expired review | Blocked. Repeat valid submit is a known baseline gap |
| I4 | Run existing corrupt-ledger and checkpoint tests against their disposable fixtures | Integrity failure blocks draft |
| L1 | Start, submit, stop and restart same fixture state | Fresh service session, pending operation and binding retained |
| L2 | Approve, stop, restart and retrieve draft before expiry | Approved state survives and verifies |
| L3 | Check stale socket behavior in isolated fixture | Bind fails without replacing the existing node. Follow README cleanup only after confirming shutdown |
| L4 | Verify audit after restart | Ledger and checkpoint agree |
