# Phase 09B known limitations

1. **Synthetic-only:** one registered ownership fixture is supported. There is no real asset, observation, file, HTTP response, or arbitrary evidence import.
2. **No model inference:** the only transport is deterministic and in-process. No network, provider, API key, billing, cloud account, local model, or fallback is present.
3. **No workflow integration:** the advisory is not called by the CLI, LangGraph graph, authenticated Unix-socket service, durable review, audit ledger, or checkpoint subsystem.
4. **Process-local duplicate guard:** request-ID reservation is held in memory by one coordinator instance. It is not durable across process restart and is not a cross-process idempotency service.
5. **No cross-observation merge:** finding and observation IDs are separate, but no deduplication index or merge operation exists. The result explicitly says deduplication was not attempted; identity derivation failure is marked uncertain and retains the evidence reference.
6. **Closed response vocabulary:** inference, uncertainty, limitation, and remediation use fixed enumerations. Free-form model explanations are intentionally unsupported to prevent ungrounded claims in this milestone.
7. **Secret detection is not general DLP:** the final-byte tripwire covers fabricated sentinels and common credential patterns. It does not prove detection of every possible secret format. The current request schema has no raw/free-text evidence field and rejects detected markers before dispatch.
8. **Runtime verification incomplete:** the execution environment supplied CPython 3.13.5, not the required CPython 3.12.14. The 3.12 grammar parse is syntax-only and is not a runtime acceptance test.
9. **Static tools unavailable:** Ruff and Mypy were not installed in the execution environment. No pass is claimed for either tool.
10. **Phase 08A release gates remain open:** the 24 Parrot host cases, unskipped listener/restart acceptance, static checks, and ADR-002 compatibility disposition are not cleared by Phase 09B.
