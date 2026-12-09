# SORA production acceptance

Phase 16 prepares the installation commands, templates, release switch and migration workflow in the repository. Tests use synthetic state and local loopback services. GitHub CI verifies the committed code and templates. Neither an Ubuntu VPS boot nor production access is implied by those checks.

| Gate | Evidence required before deployment | Status |
|---|---|---|
| Purchase and access | Approved host, Ubuntu 24.04 x86-64, budget, storage, region, console access | Pending owner and VPS |
| SSH | Approved key-only admin and sudo, second independently tested login, rollback console, effective SSH policy | Template prepared, host validation pending |
| Domain and TLS | Private name, matching deployed chain and private key, trusted client CA, renewal owner and expiry checks | Validation implemented, host material pending |
| Firewall and ingress | Rendered rules, check-only validation, SSH safety, tested private client network and approved egress | Renderer tested, host rules pending |
| Secrets and storage | Root-only environment, private UID and paths, reviewed persistent mounts, no credentials in release | Templates and preflight prepared, host inspection pending |
| Install and startup | Reviewed SHA, hash-locked installation, valid Nginx and systemd units, readiness, private socket, browser login and SSE | Locally rehearsed in fixtures, host activation pending |
| Migration | Quiesced verified source, approved encrypted transfer, new restore, session revocation, verified history, memory and knowledge, source preserved | Procedure and synthetic regression prepared, production migration pending |
| Backup destination and retention | Private capacity and free-space limits, retention, approved encrypted off-host storage and successful verification | Existing operations support, destinations and policy pending |
| Monitoring and alerts | Private checks, independent TLS and uptime probe from another fault domain, approved alert delivery and destination | Existing operations hooks, external validation pending |
| Recovery and rollback | Verified backup and isolated restoration on target environment, compatible previous release and config, post-rollback login | Local regression, target rehearsal pending |
| Owner authorization | Explicit approval for provisioning, firewall, TLS, data cutover, and activation | Pending |

Record the release SHA and checked evidence before asking for production approval. Follow the [provisioning runbook](SORA_VPS_PROVISIONING.md) and [24/7 operations runbook](SORA_24_7_OPERATIONS.md).

## Owner-run acceptance for the reviewed candidate

These checks are **pending** until the owner records results from the intended
host or a staging host with the same settings. Use synthetic data and record
the candidate SHA, approved archive SHA-256, date, and pass/fail evidence.
Never paste credentials, session cookies, or raw private logs into the PR.

- [ ] **Install and operate:** Verify the independently approved archive and
  lock using the release verifier. On the approved host confirm systemd and
  Nginx validation, socket mode 0600, effective CPU/memory/task limits and
  disk headroom. From an allowed client, check TLS, `health` and `ready`;
  also verify unauthorized ingress is rejected. Readiness is not proof of
  live provider access.
- [ ] **Providers and connectors:** From a clean reviewed source checkout,
  run the existing [owner-run live evaluation](https://github.com/ztrace054-x/My_Agent/blob/main/docs/SORA_AGENT_EVALUATION.md#optional-owner-run-live-evaluation).
  Make one consented run for each configured free-tier provider (Gemini,
  Groq), and only approved connectors. Verify grounded results and citations,
  note rate limits or failures, and stop on quota or authorization errors.
- [ ] **Browser:** On the approved HTTPS origin, verify unauthenticated
  rejection, owner login/logout, one streamed synthetic turn, cancellation,
  refresh/history, and one harmless document upload/search with a matching
  citation. Check that the custom UI remains usable on the intended devices.
- [ ] **Recovery:** Before any cutover, use the existing quiesced backup and
  verification workflow. Restore to a fresh isolated path; verify history,
  knowledge and memory, old session revocation, and new owner login. Rehearse
  the compatible rollback and post-rollback readiness without replacing live
  data. Separately verify monitor and backup timers and approved alert delivery.

Offline tests check the source-bound package and importability, canonical HTTPS
origin validation, and the startup probe's status contract. They do not
establish target-host compatibility, TLS and browser behavior, alert delivery,
real-provider or connector correctness, or production recovery.
