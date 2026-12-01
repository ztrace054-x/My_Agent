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
