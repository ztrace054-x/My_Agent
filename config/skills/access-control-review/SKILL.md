# Review server-side permission boundaries and tenant separation

**Evidence:** Identify subject, action, resource, workspace and expected decision from approved policy and implementation excerpts. Look for consistent server-side checks; quote both the policy and its enforcement point when available. Use approved evidence of returned data, protected-field reads or writes, persisted state and side effects to assess the decision. HTTP status alone is not proof.

**Decision:** A UI restriction or policy declaration alone is not proof. Prefer cited fixes for centralized checks, explicit workspace scoping, and offline allow/deny regression tests. Report conflicting policy and implementation separately.

Use exact excerpts only. If supports are incomplete or disagree, use partial, conflict, or insufficient as appropriate. Only use approved evidence. Do not run tools, probe targets, or give reproduction instructions.
