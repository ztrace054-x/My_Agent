# Threat model

| Principal or event | Trust boundary and control | Residual risk |
| --- | --- | --- |
| Outside-group Linux user | Socket and parent permissions, private state, trusted ancestor chain | Verify effective permissions, ACLs and group memberships on the deployment host. |
| Socket-group member without a role | Kernel UID and deny-before-ledger authorization | Connection activity and denial logging still consume resources. Sustained load behavior has not been measured on Parrot. |
| Submitter | Disjoint role check, assignment validation, framing and quotas | Retained evidence quotas require operator capacity management. Socket submissions have no retry key. |
| Reviewer | Assigned operation, review binding, one decision, expiry | A process under the reviewer UID can exercise reviewer authority. The interactive prompt does not establish human presence. |
| Compromised service UID or root | Same-host file protections and ledger verification | A writer of both ledger and checkpoint can replace their history. Such a principal can also affect service endpoints and logs. |
| Process crash or storage failure | Durable ledger, external-to-SQLite checkpoint, fail-closed comparison | Checkpoint publication and SQLite commit can diverge. See the recovery ADR. |
| Account retirement or clock change | Live allowlists and UTC expiry checks | Recycled UIDs inherit stale assignments. Rollback of the wall clock can extend an apparently valid review. |
| Sensitive evidence | Input bounds, best-effort masking, private storage | Unknown credential formats can survive redaction. |
