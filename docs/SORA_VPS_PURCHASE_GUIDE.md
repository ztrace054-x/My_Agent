# SORA VPS purchase guide

SORA needs a private systemd Linux VPS for one owner, a dedicated Nginx proxy, local SQLite, and outbound HTTPS to Gemini. Model inference runs remotely. The VPS handles TLS and streams, request processing, context reads, SQLite writes and backups. The resource profiles below are planning recommendations for light single-owner use with modest knowledge imports. They are not benchmarks or a performance guarantee.

| Profile | Planning assessment |
|---|---|
| 1 vCPU / 2 GB | **Recommended minimum for light use.** Keep concurrency and diagnostics modest, and reserve disk and memory for the OS, TLS, backup verification and updates. Validate latency during authorized streaming. |
| 2 vCPU / 4 GB | **Comfortable starting configuration.** More room for context processing, browser streams, backups, monitoring, and package updates. |
| 2 vCPU / 8 GB | Choose when indexed knowledge, OS agents or larger caches need more RAM. CPU headroom matches the 4 GB option. |
| 4 vCPU / 8 GB | Choose for heavier tested local processing, larger knowledge imports, multiple simultaneous streams, or competing approved maintenance tasks. Confirm the application or SQLite is actually the bottleneck before scaling. |

CPU credits and noisy-neighbor effects matter on shared compute. Measure service CPU, memory, latency, disk queue and busy time before increasing concurrency. Use a local SSD/NVMe volume with durable sync, SQLite WAL support and ordinary Linux ownership semantics. Avoid shared network filesystems for the live SQLite pair. Separate the state and archive volumes where feasible.

### Size storage and network

- Estimate live capacity from the databases and observed monthly growth, plus WAL/journal headroom, release trees, OS updates and logs. Count both SQLite databases.
- Reserve the space for retained archives plus one new full archive and a fresh restore. A conservative starting calculation is `live data + WAL headroom + (retained generations + 2) × estimated archive size + OS/releases/logs`. Keep a free-space margin above the configured warning threshold.
- Obtain a separate encrypted backup destination with access controls, independent credentials and tested key recovery. Include transfer and retrieval costs. Arrange maintenance windows for verified quiesced backups.
- HTTPS streaming usually moves text. Estimate typical monthly traffic as observed bytes per turn times expected turns, plus admin traffic, monitored probes, update downloads and backup transfer. Check bandwidth caps, burst policy and whether egress is billed. Test private-path latency to the owner and outbound reachability to the approved Gemini endpoint before activation.

### Operating system and network

Use a maintained Linux distribution with **systemd 254+**, supported security-patched CPython 3.12, Nginx, nftables, OpenSSL, and a disk filesystem supported by the backup tooling. Ubuntu 24.04 LTS and Debian 13 are candidates. Confirm the actual image includes the needed systemd release, Python build, and security updates. The repository's locked wheels and CI target Linux x86-64. Require admin console recovery, predictable private addressing, and private routing or a VPN.

A stable private address or VPN address and a canonical hostname with matching TLS are required. Public IP and public DNS are optional and depend on the private access architecture. Keep SSH restricted to approved administrator sources. Select a region for owner latency, data residency, approved provider egress, applicable obligations, backup location, and recovery access.

### Configurable monthly estimate

Fill in current quotes before ordering. Use one currency and date. An annual charge contributes its annual amount divided by 12.

| Input | Monthly value |
|---|---|
| Base instance for the chosen CPU/RAM | owner quote |
| Extra live or archive storage | capacity × quoted unit rate |
| Off-host encrypted backup storage, requests and retrieval | estimated usage × quoted rates |
| Egress and optional static address | quoted charge or applicable usage rate |
| Optional domain, monitoring, VPN, and taxes | applicable quoted charges |
| Total estimate | sum of the above |

Gemini usage is a separate cost. Compare renewal, regional, traffic and backup charges with the advertised instance quote. Choose infrastructure only after reviewing the operator's requirements and real quotes.

### Checklists

**Before purchase**

- [ ] Select a CPU/RAM profile, supported image, region, and private network design.
- [ ] Confirm console recovery, private address stability, static IP needs and TLS naming.
- [ ] Measure or estimate storage growth, archive generations, retention, and temporary restore space.
- [ ] Select encrypted backup destination, key custody, retrieval budget, and incident contacts.
- [ ] Calculate the monthly estimate using current quotes and decide the budget.

**First day**

- [ ] Patch the approved image, set up administrator SSH keys and console recovery, and validate private ingress and allowed egress.
- [ ] Verify filesystems, available disk, time sync, and the supported systemd runtime.
- [ ] Create the dedicated account, root-only configuration, and private data and backup locations.
- [ ] Install the private CA trust, certificate pair, approved firewall rules and minimal service permissions.

**Deployment**

- [ ] Publish a verified immutable release locally, record its Git SHA and rollback target, and validate the units and proxy configuration.
- [ ] Initialize the owner, start the app and proxy in order, and verify TLS, readiness, authentication, streaming and persistence.
- [ ] Rehearse stop, backup, verification, restore, session revocation and rollback before enabling scheduled backups.

**24/7 operations**

- [ ] Enable boot startup and private internal/external monitoring. Validate alert delivery through owner-approved destinations.
- [ ] Review CPU/RAM, disk/inodes, restart activity, provider status, logs, certificate expiry and backup freshness.
- [ ] Set retention and quiesced backup windows, verify isolated restore regularly, and update documented incident contacts and recovery targets.
- [ ] Record measured VPS recovery times and tested data-loss boundaries before setting an RTO or RPO.

See the [deployment](SORA_VPS_DEPLOYMENT.md) and [24/7 operations](SORA_24_7_OPERATIONS.md) runbooks for commands and validation scope.
