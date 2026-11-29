# SORA VPS provisioning

Use Ubuntu 24.04 LTS x86-64, a private IPv4/VPN interface, and the existing Nginx, systemd, SQLite, and Phase 15 operations stack. The Python CLI runs from a trusted checkout and accepts a local Git clone plus an independently reviewed full commit SHA. This avoids another configuration-management dependency and keeps Git credentials out of releases. The following host commands are for a future, approved VPS only.

## Purchase specification

| Profile | Single-owner planning assessment |
|---|---|
| 1 vCPU / 2 GB | Minimum for light text use and conservative concurrency. |
| 2 vCPU / 4 GB | Recommended starting point for routine streaming, update and backup headroom. |
| 2 vCPU / 8 GB | More memory for knowledge imports and caches at the same CPU capacity. |
| 4 vCPU / 8 GB | Consider when measured CPU or concurrent local work warrants it. |

Use SSD/NVMe with local SQLite locking and WAL support. Budget for live data plus growth, WAL, retained archives, one fresh restore, OS and release files. Include bandwidth for client streaming, updates and encrypted backup transfers. Choose a region for latency, data residency and approved outbound provider access. Use a stable private IP and a canonical name covered by the private CA. A public IP or public DNS is an operator decision, and public application access is out of scope. See the [capacity and cost worksheet](SORA_VPS_PURCHASE_GUIDE.md).

## Console bootstrap and SSH

Use an approved non-root administration account with a tested key, sudo access, an open console, and a second concurrent SSH session. Check time sync and security updates. Install packages without allowing package installation to start the distribution Nginx on the public interface. On a fresh privately firewalled host, use the distribution's service-start policy or an approved equivalent before package installation. Keep unrelated listeners disabled only after checking dependencies.

```sh
sudo apt-get update
sudo apt-get install git ca-certificates python3.12-venv nginx openssl nftables openssh-server unattended-upgrades systemd-timesyncd util-linux
sudo systemctl enable --now systemd-timesyncd.service apt-daily-upgrade.timer
timedatectl status
sudo unattended-upgrade --dry-run
sudo ss -ltnp
```

On the approved host, set `NTP=APPROVED_NTP_IPV4` and an empty `FallbackNTP=` under `[Time]` in a reviewed `/etc/systemd/timesyncd.conf.d/` drop-in. Align the configured DNS resolver and NTP server with the rendered firewall rules. Check `timedatectl timesync-status` after restart. Confirm the update dry run selects the intended Ubuntu security origin and review the site's maintenance and reboot policy.

Stage `deploy/sora/sshd-hardening.conf.example` in the approved SSH drop-in location after key validation. Use `sudo sshd -t` and `sudo sshd -T -C user=ADMIN,addr=ADMIN_IP,host=HOST` to verify the effective policy, including Ubuntu's other drop-ins. Keep the initial connection and console open across the SSH reload. Test a new independent login before closing either. The provisioning CLI does not apply SSH or firewall policy. Rendered nftables rules require check-only validation and the console-tested rollback procedure in the [deployment runbook](SORA_VPS_DEPLOYMENT.md).

## Install and configure

Use an approved patched CPython 3.12 interpreter. Run privileged commands from a root-controlled checkout of the reviewed commit. Give root access to a trusted root-owned source clone or a clone imported from a reviewed Git bundle. Keep repository credentials in the approved Git client or transfer channel. The packages above provide Ubuntu's Python venv tooling. An independently verified newer CPython 3.12 build may be supplied in place of `/usr/bin/python3.12`.

```sh
# Prepare the reviewed clone under the site's approved Git access policy.
cd /path/to/reviewed-source
sudo /usr/bin/python3.12 -m deploy.sora.provision preflight
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply bootstrap
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply install --source /path/to/reviewed-source --commit "$APPROVED_SHA"
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply configure --commit "$APPROVED_SHA" \
  --address "$PRIVATE_IPV4" --clients "$PRIVATE_CIDR" --admin "$ADMIN_IPV4" \
  --dns "$RESOLVER_IPV4" --ntp "$NTP_IPV4" --hostname "$TLS_HOSTNAME"
sudoedit /etc/sora/sora.env
sudoedit /etc/sora/operations.toml
```

The release installer archives the pinned Git object, installs hash-locked wheels into its own venv, runs pip check, and writes the release marker only after success. Existing completed releases are reused. An incomplete directory is preserved for operator review and cannot be activated. Configuration creates missing files and refuses to replace divergent installed templates. Review and install changed units or proxy configuration separately while services are stopped. Keep the root-only Nginx digest in sync with the approved rendered file and validate before restarting. Install the approved full chain, private key, and verifying CA at the Phase 14 TLS paths plus `/etc/sora-proxy/tls/ca.pem`. Control ownership and group readability as in the deployment runbook. Keep credentials in the root-only environment file. Development and staging examples are separate, with empty keys. The auth DB follows the application database automatically in its sibling `.sora-auth` directory. Align the runtime socket, database and operations configuration. The standard units restrict storage to the documented service directories. An alternate storage mount requires reviewed unit path permissions.

From the installed release directory, initialize the owner with the service UID before first activation. For migrated data, verify the existing owner rather than reinitializing.

```sh
cd "/opt/sora/releases/$APPROVED_SHA"
sudo -u sora .venv/bin/python -m app.conversation.auth init --db /var/lib/sora/data/conversations.sqlite3
sudo /usr/bin/python3.12 -m deploy.sora.provision validate --commit "$APPROVED_SHA"
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply activate --commit "$APPROVED_SHA"
sudo /usr/bin/python3.12 -m deploy.sora.provision health
sudo /usr/bin/python3.12 -m deploy.sora.provision status
```

Activation validates Nginx under the service identity, certificate date and chain/hostname, and application preflight. It checks origin health before starting the proxy. From an approved private client, verify HTTPS and authenticate through the browser, then follow the [production acceptance gate](SORA_PRODUCTION_ACCEPTANCE.md). Enable service boot and the monitoring timer only after approval. Backup timers remain opt-in.

## Upgrades, operations and recovery

Use `python -m deploy.sora.provision` with `validate`, `health`, or `status` for checks and with `--apply start|stop|restart|backup|restore` for the approved host. Pause the backup timer before upgrade or rollback. Stage the new release as above. Review database compatibility, including support in the previous binary and matching runtime/proxy units. An application switch preserves the configured database. The tool verifies a pre-switch backup through the Phase 15 job and atomically changes the release symlink. It reports failure without automatically reverting the binary or data.

```sh
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply activate --commit "$NEW_SHA" --confirm-compatible-data
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply rollback --commit "$PRIOR_SHA" --confirm-compatible-data
```

If the new release cannot start, the normal backup cannot run. After reviewing the failure and compatibility, use `--use-pre-upgrade-backup` on rollback. The command checks the recorded release pair and verifies the recorded archive before switching code. It leaves the database in place. Retain and test compatible unit/proxy configuration for the previous release. Verify private HTTPS, fresh owner sign-in, stored history, and SSE after the switch.

For migration, quiesce the source and create and verify a Phase 11/15 archive. Use only the approved encrypted transfer path and an independently authenticated source or digest. On the destination, give the service user access to the private incoming archive. Stop both services and use the provisioning CLI from an already selected release. On a fresh destination with no selected release, add `--commit "$APPROVED_SHA"` to select the installed migration worker.

```sh
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply migrate --archive "$INCOMING_ARCHIVE" --destination restore-reviewed
```

The destination is new, private, and beneath the restore root. Restore revokes copied sessions. Validate the restored copy with isolated health, fresh owner authentication, completed conversations, memory and knowledge, and compare its inventory against the reviewed archive. Preserve the source and the destination's original data. A cutover is a separate approved edit to both environment and operations TOML followed by controlled startup. [Backup and restore](SORA_BACKUP_RESTORE.md) · [Operations](SORA_24_7_OPERATIONS.md)
