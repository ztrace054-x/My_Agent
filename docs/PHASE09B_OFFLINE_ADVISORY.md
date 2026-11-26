# Phase 09B — offline synthetic advisory contract

**Status:** isolated implementation candidate. This package is not a production LLM integration and is not connected to either Phase 08A review path.

## Scope and trust boundary

Phase 09B adds a separate `app.advisory` package. It reads exactly one package-owned fixture, `synthetic-ownership-missing-v1`, whose raw bytes are pinned by SHA-256 in `app/advisory/fixtures.py`. Callers provide only a constrained request ID and the fixed fixture ID. There is no `synthetic=true` flag, arbitrary observation import, asset-name input, or caller-supplied fixture data.

The coordinator accepts only the exact `OfflineFakeTransport` class. It has no network, shell, subprocess, socket, LangGraph, durable-review, reviewer-authentication, approval, scope, audit, or checkpoint imports. It returns an advisory outcome only. It cannot approve, authorize, submit, or mutate application review state.

## Contract

1. The registry verifies fixture identity, version, exact schema, and raw-byte SHA-256.
2. The projection includes only schema version, opaque request ID, fixture identity/version/digest, and typed evidence facts.
3. Serialization is canonical UTF-8 JSON. The final serialized bytes are reparsed and checked for exact fields, strict types, size, duplicate keys, and secret markers before dispatch.
4. The fake transport records dispatch attempts, exact request bytes, request and response sizes, and outcomes. It never communicates outside the process.
5. The response validator bounds bytes before parsing, rejects duplicate keys, malformed/truncated JSON, unknown evidence references, unsupported inference codes, invalid confidence, missing uncertainty, extra fields, and all tool/command/approval/authorization fields.
6. Human-review-required is set by application code and is always true for this result. Supplied facts, proposed inferences, limitations, remediation, confidence, uncertainty, and provenance remain separate.

The response schema uses closed enumerations rather than model-authored free text. This is intentional: unsupported factual claims cannot enter the result as arbitrary prose. The application maps accepted inference, uncertainty, limitation, and remediation codes to fixed local text.

## Secret handling

The accepted request has no raw observation or free-text evidence field. A final-byte tripwire checks test sentinels, credential assignments, bearer/basic tokens, common API-key forms, and JWT-like strings. A secret-bearing request is rejected before `send`; it is not echoed or logged. The response boundary applies the same fail-closed check. Logs contain only outcome categories and byte/attempt counts. A harmless control marker in the schema-permitted opaque request ID is retained and tested.

This is fail-closed serialization-boundary protection, not a claim that arbitrary unknown secret formats can be detected. No raw observation is accepted by this milestone.

## Identity and evidence preservation

The deterministic `finding_id` is derived from the finding kind and identity version. `observation_id` is derived separately from fixture identity, fixture digest, and local evidence reference. The two identifiers answer different questions. Cross-observation deduplication is not performed. If identity derivation fails, the result retains supplied facts, returns no identity IDs, and explicitly marks deduplication uncertainty; no observation is merged or discarded.

## Terminal outcomes

- `completed`
- `invalid_request`, `invalid_fixture`, `secret_rejected`, `request_too_large`
- `duplicate_request`, `request_identity_conflict`
- `transport_timeout`, `transport_failure`
- `invalid_response`

A request ID is reserved before dispatch. A timeout, ambiguous failure, or invalid response is not automatically retried. Reusing the same request ID does not produce another send. Invalid requests and fixtures produce zero transport sends.

## Running

The contract uses only the Python standard library and the project's existing pytest installation. From the project root:

```bash
python -m pytest -q tests/test_advisory_contract.py tests/test_advisory_coordinator.py tests/test_advisory_validation.py tests/test_advisory_boundaries.py
```

The Phase 08A application dependency set is unchanged. The package is intended for the release comparison runtime CPython 3.12.14 on Linux x86_64. A test run under another interpreter is supplemental and must not be described as baseline acceptance.

## Non-goals

No live reconnaissance, target testing, exploit execution, autonomous tool use, network transport, model inference, paid/free-tier API, provider credential, billing check, account entitlement, external fallback, approval action, deployment, or merge is included. A real provider requires a separately approved milestone and independent account cost/retention evidence.

## Operational limitations

Request-ID reservation and duplicate suppression are process-local to one coordinator instance. There is no durable reservation store, cross-process idempotency, quota ledger, or restart reconciliation in this contract milestone. After a coordinator process exits, a new instance has no durable record of prior request IDs. This is acceptable for the offline fixture harness and is not a claim of production delivery semantics.

## Distribution integrity metadata

The original `MANIFEST.json` and `SHA256SUMS.txt` are preserved as Phase 08A baseline files and are not rewritten. In the complete Phase 09B distribution, use the generated `PHASE09B_MANIFEST.json` and `PHASE09B_SHA256SUMS.txt` for the full package inventory. The detached ZIP `.sha256` file verifies the archive as a whole.
