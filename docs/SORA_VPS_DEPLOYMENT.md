# SORA private VPS deployment

Phase 14 prepares configuration for a dedicated Linux VPS. The host commands below are for a later owner-approved installation. The repository rehearsal uses temporary directories, synthetic data, a self-signed test certificate, and loopback listeners. It does not require a VPS, live Gemini access, public DNS, or a trusted public certificate.

## Architecture and prerequisites

```text
Approved private network or existing VPN
    └─ HTTPS and optional private HTTP redirect
         └─ dedicated Nginx instance
              └─ /run/sora/origin/proxy.sock (0600)
                   └─ SORA owner-authenticated application
                        ├─ private conversation and auth SQLite files
                        └─ outbound DNS and HTTPS to reach Gemini
```

Use a dedicated systemd Linux instance with Nginx, OpenSSL, nftables, and a supported security-patched CPython 3.12 runtime. The current CI uses 3.12.16 and the Linux x86-64 wheel lock. Select the private address, trusted client CIDR, administration source, private resolver and time source before installation. Adapt the explicit IPv4 example to a real VPN or private network. Use a local filesystem with SQLite locking, durable sync, WAL support, and Linux no-replace rename. Keep root console access for firewall recovery. Check distro security updates before activation. Keep any distribution-provided default Nginx service and default virtual host stopped. The two prepared units own this deployment.

Nginx provides TLS, a verified local upstream over a Unix socket, and unbuffered SSE. The backend opens no application TCP listener in HTTPS mode. The proxy only forwards required browser headers and never forwards arbitrary forwarding headers. The exact canonical Host is checked at both layers. The app still requires the initialized owner session for protected API routes. The login shell and health routes are reachable only through the private ingress. WebSocket support is unnecessary. [Nginx proxy documentation](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)

## Dedicated account and storage

Future operator commands, run from a trusted checkout or release:

```sh
sudo groupadd --system sora
sudo useradd --system --gid sora --home-dir /var/lib/sora --shell /usr/sbin/nologin sora
sudo install -d -o root -g root -m 0755 /opt/sora /opt/sora/releases
sudo install -d -o root -g root -m 0700 /etc/sora
sudo install -d -o root -g sora -m 0750 /etc/sora-proxy /etc/sora-proxy/certs
sudo install -d -o sora -g sora -m 0700 /var/lib/sora /var/lib/sora/data
sudo install -d -o sora -g sora -m 0700 /var/lib/sora/restores /var/backups/sora
```

| Location | Ownership and purpose |
|---|---|
| `/opt/sora/releases/<verified-commit>` and `/opt/sora/current` | Root-managed, service-readable immutable release and current release symlink. |
| `/etc/sora/sora.env` | Root-owned 0600 systemd environment file. PID 1 loads it for SORA. |
| `/etc/sora-proxy/nginx.conf` and `/etc/sora-proxy/tls` | Root-controlled configuration and TLS material readable by the proxy. Private key mode 0640 with group `sora`. |
| `/var/lib/sora/data/conversations.sqlite3` | Service-owned conversation store. The adjacent `.sora-auth/conversations.sqlite3.sqlite3` is the owner store. Keep both databases and their SQLite sidecars on the local persistent volume. |
| `/run/sora/origin/proxy.sock` | Service-owned 0600 socket in a 0700 runtime directory. The adjacent guard lock and runtime directories are disposable. |
| `/run/sora-proxy` | Private proxy runtime, PID and request buffering files. |
| `/var/backups/sora` and `/var/lib/sora/restores` | Private archives and fresh restore destinations. Prefer a separate local backup volume. Keep completed backups outside release trees. |
| systemd journal | Structured application and service lifecycle logs. Restrict journal readers and configure host-level disk limits and retention. |

The built-in socket is owner-only, so the dedicated Nginx instance uses the same service UID. Treat the proxy as trusted infrastructure. The proxy's systemd filesystem view hides application state, backups, and SORA configuration. The application unit hides proxy configuration and TLS material. Same-UID processes are within the same trust boundary on the host. Run no unrelated process as `sora`. The application has an empty capability set. The proxy has only `CAP_NET_BIND_SERVICE` for ports 80 and 443. The units use filesystem and kernel restrictions while allowing Unix sockets, DNS and outbound HTTPS. [systemd execution sandbox](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)

## Prepare a release and configuration

Set `COMMIT` to the reviewed candidate and verify the checkout supplies that exact commit. The release must have a root-managed interpreter environment. Install the requirements with wheel and hash verification.

```sh
COMMIT=$(git rev-parse HEAD)
RELEASE="/opt/sora/releases/$COMMIT"
sudo install -d -o root -g root -m 0755 "$RELEASE"
git archive "$COMMIT" | sudo tar -x -C "$RELEASE"
sudo /usr/local/bin/python3.12 -m venv "$RELEASE/.venv"
sudo "$RELEASE/.venv/bin/python" -Im pip --isolated install \
  --index-url https://pypi.org/simple --require-hashes --only-binary=:all: \
  -r "$RELEASE/requirements-linux-cp312.lock"
sudo "$RELEASE/.venv/bin/python" -m pip check
sudo install -o root -g root -m 0600 deploy/sora/sora.env.example /etc/sora/sora.env
sudoedit /etc/sora/sora.env
sudo install -o root -g sora -m 0640 deploy/sora/nginx.conf /etc/sora-proxy/nginx.conf
sudoedit /etc/sora-proxy/nginx.conf
sudo install -o root -g root -m 0644 deploy/sora/sora.service deploy/sora/sora-proxy.service /etc/systemd/system/
```

Match `SORA_HTTPS_ORIGIN`, the Nginx server name, and the fixed redirect origin. Set the private listen address and client CIDR in Nginx. The environment example has an empty key and reserved hostname. Populate the Gemini key through an approved secret channel or the root-only editor. Avoid shell arguments, shell history, version control, logs, and build artifacts. Use a separate untracked environment and fresh data for development or staging. The production preflight requires a valid Gemini profile, initialized owner, private paths, and at least `SORA_MIN_FREE_MIB` of free state space. An empty Gemini key permits local-only startup; inference remains unavailable. The application validates the canonical origin and socket path at startup. Readiness checks make no provider request.

### Certificates

Use certificates issued for the private hostname by the selected trusted CA. Arrange issuance and renewal through the operator's private PKI. Distribute its CA to authorized clients and monitoring. Validate SAN, dates, chain, and key pairing before making a version active. The listed TLS and firewall templates require no inbound public ACME challenge.

Future operator example with the verified chain and key available under a root-only staging directory. Run the pairing check in Bash.

```bash
CERT_VERSION=$(date -u +%Y%m%dT%H%M%SZ)
CERT_DIR="/etc/sora-proxy/certs/$CERT_VERSION"
sudo install -d -o root -g sora -m 0750 "$CERT_DIR"
sudo install -o root -g sora -m 0640 /root/sora-cert-stage/fullchain.pem "$CERT_DIR/fullchain.pem"
sudo install -o root -g sora -m 0640 /root/sora-cert-stage/privkey.pem "$CERT_DIR/privkey.pem"
sudo openssl x509 -in "$CERT_DIR/fullchain.pem" -noout -dates -checkend 1209600
sudo openssl x509 -in "$CERT_DIR/fullchain.pem" -noout -ext subjectAltName
cmp <(sudo openssl x509 -in "$CERT_DIR/fullchain.pem" -pubkey -noout) \
    <(sudo openssl pkey -in "$CERT_DIR/privkey.pem" -pubout)
sudo ln -s "$CERT_DIR" /etc/sora-proxy/tls.next
sudo mv -T /etc/sora-proxy/tls.next /etc/sora-proxy/tls
```

For renewal, remember the prior symlink target and validate the new configuration with `nginx -t` before `sudo systemctl reload sora-proxy.service`. Check the certificate seen by an authorized client. Restore the previous symlink target on validation failure. Monitor expiry and schedule renewal with the private CA before the alert threshold.

### Firewall

Render `deploy/sora/sora-vps.nft` using the real admin source, private client CIDR and listen address, DNS resolver, and time source. Apply only to a dedicated static IPv4 instance without competing firewall managers. Review IPv6, DHCP, VPN transport, update mirrors, and the cloud firewall before using the drop policies. The example permits TCP 443 egress because Gemini and update hosts can change IPs. Enforce destination-level policy at an approved egress gateway if required. Restrict SSH to the administration source and disable password login under the site's SSH policy. Port 80 is private and only serves the redirect. Remove its rule and listener if every client uses HTTPS directly.

Future operator commands, with a known-good console and a second SSH session:

```sh
sudo install -o root -g root -m 0600 deploy/sora/sora-vps.nft /etc/sora/sora-vps.nft
sudoedit /etc/sora/sora-vps.nft
sudo nft --check --file /etc/sora/sora-vps.nft
sudo nft --file /etc/sora/sora-vps.nft
sudo nft list table inet sora_vps
# From the console if approved rollback is needed
sudo nft delete table inet sora_vps
```

Use an existing firewall policy for rollback where applicable. Test an independent SSH login and authorized HTTPS before persisting the rules in the host's nftables configuration. Persist only the reviewed table, and document any cloud security-group equivalents. The supplied rules expose no SQLite or application TCP port.

## First start and verification

For an initial install, point `current` at the verified release. Initialize the owner interactively with the exact database path. Use a dedicated admin terminal and the service UID.

```sh
sudo ln -s "$RELEASE" /opt/sora/current
cd /opt/sora/current
sudo -u sora /opt/sora/current/.venv/bin/python -m app.conversation.auth init \
  --db /var/lib/sora/data/conversations.sqlite3
sudo systemd-analyze verify /etc/systemd/system/sora.service /etc/systemd/system/sora-proxy.service
sudo systemctl daemon-reload
sudo systemctl start sora.service
sudo systemctl start sora-proxy.service
sudo systemctl status sora.service sora-proxy.service
```

Run Python CLI commands from `/opt/sora/current` so its local modules resolve. The Nginx unit runs `nginx -t` before each start. For a repeatable manual check once the runtime directory exists, run:

```sh
sudo -u sora /usr/sbin/nginx -t -p /run/sora-proxy/ -c /etc/sora-proxy/nginx.conf
```

From an authorized client with the approved CA installed, verify both HTTP statuses and bodies. Example values below are documentation addresses.

```sh
HOST=sora.example.test
ADDRESS=192.0.2.10
curl --fail --silent --show-error --max-time 5 --resolve "$HOST:443:$ADDRESS" "https://$HOST/api/v1/health"
curl --fail --silent --show-error --max-time 5 --resolve "$HOST:443:$ADDRESS" "https://$HOST/api/v1/ready"
```

Expect liveness 200 and readiness 200. A 503 readiness body gives a coarse dependency reason. Confirm protected routes reject anonymous requests before signing in through a browser. Inspect a representative saved conversation and, for authorized provider data, verify streaming and cancellation. Enable boot startup after checks pass with `sudo systemctl enable sora.service sora-proxy.service`. Nginx can return 502 during an origin restart until the private socket becomes available again.

## Monitoring, backups, and stop procedure

- Probe health and readiness over private HTTPS with the trusted CA, recording status and timing only. See the [health contracts](SORA_OPERATIONS.md). Alert on sustained readiness failure and separately on loss of liveness. On the host, use `sudo -u sora curl --fail --unix-socket /run/sora/origin/proxy.sock http://sora.example.test/api/v1/ready` to distinguish origin problems from proxy problems. Substitute the canonical host.
- Monitor the two unit states and restart counts with `systemctl show sora.service sora-proxy.service -p ActiveState -p Result -p NRestarts`. Inspect a limited journal window with `sudo journalctl -u sora.service -u sora-proxy.service --since '15 minutes ago'`. Use structured failure reasons and stages for provider diagnosis. Proxy request and runtime error logs are suppressed to avoid request metadata disclosure.
- Check free bytes and inodes with `df -P /var/lib/sora /var/backups/sora` and `df -Pi /var/lib/sora /var/backups/sora`. Set alerts above the startup minimum and budget at least one new full archive plus verification and restore space. Readiness checks SQLite access and writer reservations. Verified backup provides the integrity and foreign-key checks.
- Coordinate an approved maintenance window, stop the proxy and application, wait for both to become inactive, and stop owner, memory, knowledge, and other external writers. Inspect the journal for a completed application shutdown and verify the private socket disappeared. A shutdown failure requires investigation before trusting the cutover state. The backup command checks the service lock and both SQLite writer slots.

```sh
sudo systemctl stop sora-proxy.service sora.service
sudo systemctl show sora.service sora-proxy.service -p ActiveState -p Result
test ! -S /run/sora/origin/proxy.sock
cd /opt/sora/current
ARCHIVE="/var/backups/sora/backup-$(date -u +%Y%m%dT%H%M%SZ)"
sudo -u sora .venv/bin/python -m app.conversation.backup create --quiesced \
  --db /var/lib/sora/data/conversations.sqlite3 --output "$ARCHIVE" >/dev/null
sudo -u sora .venv/bin/python -m app.conversation.backup verify "$ARCHIVE" >/dev/null
```

Report the exit statuses of both backup steps to the approved monitoring system, with success only after verification. Alert on a failed or missed backup and verify a restore on an agreed cadence. Retain multiple verified generations according to the approved RPO, disk capacity, and retention policy. Keep an encrypted off-host copy through a separately approved channel. The [Phase 15 operations runbook](SORA_24_7_OPERATIONS.md) provides an opt-in timer. Safe automation requires an approved maintenance window, external writer coordination, a destination, and failure notification and restart policies.

## Upgrade, rollback, and database recovery

1. Stage a new immutable release. Quiesce and verify a fresh backup before moving the release pointer. Record the current release and its matching configuration versions.
2. While both units are stopped, atomically change the symlink with a fresh sibling name. For example, `sudo ln -s "$RELEASE" /opt/sora/current.next` followed by `sudo mv -T /opt/sora/current.next /opt/sora/current`. Validate matching unit and proxy config files, then start and check SORA before restoring proxy access.
3. For code rollback, stop both units and repeat the symlink operation with the recorded prior release. Keep the existing database path when the schema is compatible. Verify readiness, fresh sign-in, representative saved content, and cancellation before returning to service. A pre-Phase-14 release lacks the managed socket override and preflight module, so it requires separately validated matching units and proxy configuration before any code rollback to it.
4. For database recovery, keep services stopped. Verify the chosen archive and restore into a new private directory. Keep the original database and archive. Point `MY_AGENT_DB` to the verified restored database only after owner approval for cutover. The runtime socket path stays stable.

```sh
RESTORE="/var/lib/sora/restores/restore-$(date -u +%Y%m%dT%H%M%SZ)"
cd /opt/sora/current
sudo -u sora .venv/bin/python -m app.conversation.backup verify "$ARCHIVE" >/dev/null
sudo -u sora .venv/bin/python -m app.conversation.backup restore "$ARCHIVE" --output "$RESTORE" >/dev/null
```

Confirm the prior session is rejected against the restored copy and the original password permits fresh login. Verify completed and interrupted messages and account for writes after the snapshot. Follow the [Phase 11 recovery runbook](SORA_BACKUP_RESTORE.md) and the [credential rotation procedure](SORA_SECURITY_HARDENING.md). Never replace the live database in place or automate schema downgrade or data rollback.

## Security checklist and rehearsal scope

- [ ] Provision the dedicated UID, private storage, approved private ingress, resolver, and console recovery.
- [ ] Install root-controlled release, environment, proxy configuration and TLS files with reviewed permissions.
- [ ] Verify effective systemd sandboxing and outbound DNS/TLS on the intended VPS distribution.
- [ ] Verify private Nginx ingress and firewall with an authorized client and independent administration session.
- [ ] Configure readiness, restart, disk, expiry and backup alerts, plus retention and an approved encrypted backup destination.
- [ ] Rehearse quiesced upgrade, compatible code rollback, and fresh-directory restore before enabling continuous service.

`tests/test_vps_deployment.py` verifies service preflight, systemd template syntax when the verifier is available, and the actual Nginx configuration and TLS proxy round trip when Nginx and OpenSSL are available. It exercises private socket permissions, redirect, denied client addresses, health, owner login, SSE, SIGTERM, backup, restore, and session revocation. CI can rehearse a compatible synthetic release switch without Git history. The local rehearsal additionally selected archived Phase 13 commit `da7680e974ebaace96205b9df8a066f9b14d2c00`, used a matching Nginx configuration for its legacy socket, and confirmed fresh sign-in and saved data on the original synthetic database. The firewall template passed `nft --check` inside an isolated network namespace. Effective systemd namespace enforcement, production certificates and routing, and host firewall deployment require a later controlled VPS test.
