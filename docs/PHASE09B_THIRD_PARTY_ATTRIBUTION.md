# Phase 09B third-party attribution and dependency disposition

- No third-party source code, framework, scanner, agent runtime, or external repository implementation was copied into the Phase 09B application code.
- The Burp AI Agent, Nuclei, BBOT, Strix, Shannon, reconFTW, AutoPentest AI, Burp MCP, AIRecon, and HexStrike AI patterns are used only as independently described engineering references in the supplied Stage 2 architecture material.
- No new Python dependency was introduced. `requirements.txt` and `requirements-linux-cp312.lock` are unchanged.
- The distribution package retains the original Phase 08A hash-locked wheelhouse byte-for-byte. Its existing wheel metadata and licensing declarations remain the original package's responsibility; Phase 09B does not add or modify those distributions.
- This note is not a legal opinion, an upstream provenance attestation, or a substitute for the original dependency license metadata and notices.
