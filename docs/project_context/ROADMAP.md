# Roadmap

Phase 02.1 local acceptance is complete with 24 passing tests. See [Current status](CURRENT_STATUS.md).

## Completed Phase 03 · Scope Intelligence

- **Responsibility:** Validate versioned, operator-supplied scope documents and return reproducible allow or deny decisions for exact local asset IDs.
- **Inputs and models:** ScopePolicy (version, exact allowlist, optional exclusions), ScopeRequest (asset ID), ScopeDecision (allowed, reason code, policy version).
- **Outputs:** A deterministic decision for the workflow and a concise reason for the CLI. Exclusions take precedence. Empty, malformed or unknown scope fails closed.
- **Security boundary:** Local configuration only. No discovery, DNS resolution, external requests or execution based on scope metadata. Do not treat scope membership as authenticated approval.
- **Integration:** Reuse existing asset ID rules. Keep the current scope JSON compatible through an explicit adapter and pass the decision to the existing scope node before human review.
- **Unit and integration tests:** Validate schema versions, exact matches, exclusion precedence, empty and malformed policies, duplicate keys and unknown assets. Exercise CLI and graph paths to prove a deny stops before the approval prompt.

## Separate follow-up proposals

Consider authenticated reviewer identity, durable approvals and broader evidence format coverage. The current pattern-based redactor is best effort. A later phase may address approval auditability or broader evidence safeguards after separate authorization. Phase 04 is complete.

## Phase 04 · Approval audit

Phase 04 implements local decision persistence and integrity validation. Possible follow-ups include authenticated reviewer identity and an independently protected chain anchor.

## Phase 05 · Local audit checkpoints and recovery

Phase 05 local implementation covers pinned verification, rollback detection and recovery to a new path. Independent external trust requires separately authorized infrastructure.

## Phase 06 · Durable authenticated review

Phase 06 deployment acceptance still requires distinct Linux accounts and a host Unix-socket integration run. Phase 07 is outside the current scope.

## Phase 07 · Offline inventory review

Implement operator-supplied metadata intake, scope enforcement, redaction, mock assessment, human review, and audit-gated draft generation. Next, verify Phase 06 on Parrot Linux with distinct Linux accounts, then evaluate binding structured defensive assessments to the authenticated review path.
