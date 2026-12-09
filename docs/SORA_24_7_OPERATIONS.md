# SORA 24/7 operations

SORA remains behind the dedicated private Nginx TLS proxy. The application and proxy use systemd for restart and boot startup. An independent private-network monitor checks HTTPS end to end. A local timer samples the private Unix socket and systemd counters, and an opt-in maintenance timer uses the Phase 11 backup engine. Local Journal notifications are the default. All VPS commands below are preparation for a future approved VPS.

## Locally tested

The backend tests use synthetic SQLite files, a fixture provider, private loopback and Unix sockets, and temporary certificates. The test supervisor starts and stops real child processes. The units are verified with `systemd-analyze`, and the Nginx TLS path is tested using a real local Nginx binary. These tests exercise restart recovery, quiescence, an independent busy SQLite writer, backup failure, readiness, capacity rejection, rotating diagnostics, restore failure, session revocation, and release-pointer rollback. They do not run a production systemd manager, reboot the host, configure real alert destinations, or enable timers.

```sh
SORA_LIVE_IDENTITY=0 SORA_RAG_LIVE=0 python -m pytest -q -s -ra \
  tests/test_sora_24x7.py tests/test_vps_deployment.py
```

The drill prints elapsed times for stop/backup/verify/restart, crash-to-ready, and restore verification, plus the archived snapshot age at the synthetic crash. It checks that one completed turn written after the backup point is absent from the restored copy and remains present in the original. These measurements are workload-specific. Production RTO also includes detection, archive retrieval, operator cutover, and external checks. Production RPO depends on the last successful verified archive and the subsequent writes.

## Future VPS setup and service lifecycle

Follow the [VPS deployment runbook](SORA_VPS_DEPLOYMENT.md) for the account, certificates, firewall, verified release archive, secrets, and initial owner. Use systemd 254 or newer for the restart backoff directives. Install Phase 15's matching units, proxy config, root-only TOML and any approved resource drop-ins. Set the TOML database path, socket, and origin to the application's actual settings. Give the backup and restore roots to `sora` with private permissions. Keep the release tree and operations configuration root-controlled.

```sh
sudo install -o root -g root -m 0600 deploy/sora/operations.toml.example /etc/sora/operations.toml
sudoedit /etc/sora/operations.toml
sudo install -o root -g root -m 0644 deploy/sora/sora.service deploy/sora/sora-proxy.service \
  deploy/sora/sora-ops@.service deploy/sora/sora-monitor.timer deploy/sora/sora-backup.timer \
  deploy/sora/sora-backup-verify.timer /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/sora.service /etc/systemd/system/sora-proxy.service \
  /etc/systemd/system/sora-ops@.service /etc/systemd/system/sora-monitor.timer \
  /etc/systemd/system/sora-backup.timer /etc/systemd/system/sora-backup-verify.timer
sudo systemctl daemon-reload
sudo systemctl start sora.service
sudo systemctl start sora-proxy.service
sudo systemctl show sora.service sora-proxy.service -p ActiveState -p Result -p NRestarts
sudo systemctl enable sora.service sora-proxy.service
sudo systemctl enable --now sora-monitor.timer
```

The app runs the deployment preflight, starts, and verifies both liveness and readiness directly on the socket before its start job succeeds. Both units back off from 5 to 30 seconds and permit four starts per 300 seconds. A burst limit stops repeated restarts. Check unit result and the App Journal before resetting a failed unit, then use `sudo systemctl reset-failed sora.service sora-proxy.service` after correcting the cause. Startup at boot checks the same configuration, and SQLite repairs unfinished turns once the process lock is available. A restart with a healthy app does not require provider traffic.

For maintenance, disable or stop the approved backup timer first to keep a new cycle from starting. Stop the proxy before the app, wait for both to stop, and verify their state and the socket. Start the app first and verify readiness before starting the proxy. Re-enable the timer only under the approved schedule.

```sh
sudo systemctl stop sora-backup.timer
sudo systemctl stop sora-proxy.service sora.service
sudo systemctl show sora.service sora-proxy.service -p ActiveState -p Result -p MainPID
test ! -S /run/sora/origin/proxy.sock
# After maintenance
sudo systemctl start sora.service
sudo systemctl start sora-proxy.service
```

## Future VPS monitoring, resource controls, and alerts

The internal timer checks the private origin and samples service/PID state, restart counters, app uptime, cgroup CPU interval and current RAM, disk free space on the state, archive, and restore volumes, active origin connections/SSE/workers, owner-store readiness, and observed provider state. It records SQLite accessibility from readiness and integrity from a verified archive. It avoids running a full integrity scan against an active database. The provider status reflects the last observed application outcome. Monitoring spends no provider tokens. A new process with no observed outcome can report disconnected until an authorized turn completes.

`/api/v1/operations` requires a local marker header on the owner-only Unix socket. Nginx explicitly blocks the route and strips the marker from upstream requests. The report contains no key, session data, prompt, response, or provider model. If a disk probe fails, the report preserves readiness and any low-space alerts from the remaining volumes, sets `disk_free_mib` to null, and emits the path-free `disk_probe_failed` warning. The internal timer writes a bounded JSONL diagnostics history and a current summary in root-only `/var/lib/sora-ops`. Application and lifecycle logs go to the Journal.

```sh
sudo systemctl start sora-ops@monitor.service
sudo cat /var/lib/sora-ops/monitor.json
sudo journalctl -u sora.service -u sora-proxy.service -u 'sora-ops@*' --since '30 minutes ago'
sudo journalctl --disk-usage
df -P /var/lib/sora /var/backups/sora
df -Pi /var/lib/sora /var/backups/sora
```

Configure warnings and critical levels in `operations.toml` for CPU, memory and free storage. A CPU percentage of 100 is one logical core. Use the [purchase guide](SORA_VPS_PURCHASE_GUIDE.md) to size and tune them. The environment controls connection, request, SSE and provider worker counts and request/stream duration. Limits preserve eight slots for health and cancellation. Configure lower values when the host is small, and keep the stream duration compatible with the provider timeout. Use `resources.conf.example` as an optional systemd drop-in for CPU quota, memory pressure and hard limit, task limit, and bounded temporary mounts. Validate actual settings before enabling them. Memory limits can terminate the app, and CPU quotas shift latency. Persistent SQLite and archives remain on dedicated storage and need their own disk alerts and capacity plans.

The Journal supports bounded persistent storage and time-based retention. `journald.conf.example` is a host-wide policy example. Review it with the operator before putting it under `/etc/systemd/journald.conf.d/`. Use `journalctl --disk-usage` and `sudo journalctl --rotate` after applying the approved policy. Export the allowlisted diagnostics JSONL files or the current summary through the approved incident channel. Avoid exporting raw Journal output outside the trusted operator boundary.

Local alert codes cover unavailable/not-ready services, SQLite and owner failures, observed provider errors, repeat restarts, CPU/RAM/disk thresholds, missing or overdue backups, verification and restore failures, and failed service recovery. The notifier interface and fan-out emit only event, severity and epoch. A failed adapter cannot publish its exception or prevent other adapters from receiving the event. Future adapters may map the same fields to email, webhooks, Telegram, or local tooling. Keep adapter credentials in its own restricted secret configuration. Approve the destinations and test with a mock sink before enabling delivery. The supplied units send local Journal notifications only.

### Independent uptime checker

From another private host outside the VPS fault domain, schedule a certificate-validating request to the canonical HTTPS liveness URL. Set a response timeout and alert on DNS/connect failure, failed TLS validation, non-200 status, incorrect liveness body, or stale probes. Inspect readiness separately. An internal timer stops reporting if the entire VPS is down. The independent checker should have a separate alert and heartbeat path. It needs private routing and the approved CA. It needs no owner session.

```sh
set -o pipefail
curl --fail --silent --show-error --max-time 5 https://sora.example.test/api/v1/health |
  python -c 'import json,sys; sys.exit(json.load(sys.stdin)!={"status":"ok","version":1})'
```

## Future VPS scheduled backup and restore

The optional backup task serializes with verify and restore. It verifies archive capacity before downtime, requires both managed units to be active, then stops proxy and app in that order. It confirms both are inactive with zero main PID and successful shutdown. Phase 11 then takes the service lock and both SQLite writer reservations, copies and verifies the databases, and publishes an archive without replacing existing data. The orchestration verifies the published archive again and records the cutoff and verification status. Restore uses a new directory and revokes sessions on the copy. The coordinator drops to the `sora` UID for all archive work.

The backup task attempts to restart the app and requires readiness before starting the proxy, even if snapshot creation or verification fails. A failed restart is reported independently. If the entire VPS loses power mid-cycle, inspect units, readiness and the latest archive after reboot. Do not treat an unrecorded or staging directory as verified. A failed or missing backup never replaces the live database or discards a known-good archive.

Select a maintenance window, ensure owner, memory, knowledge and other jobs do not start during it, and perform one manual quiesced cycle on the VPS before enabling the timer. Use a separate approved verification window. The timer uses UTC and does not catch up missed backups on reboot. A missed cycle alerts through freshness monitoring instead of taking the service down outside the window.

```sh
sudo systemctl start sora-ops@backup.service
sudo systemctl start sora-ops@verify.service
sudo cat /var/lib/sora-ops/backup.json
sudo journalctl -u sora-ops@backup.service -u sora-ops@verify.service --since today
# Only after the VPS process-level and restart checks pass
sudo systemctl enable --now sora-backup.timer sora-backup-verify.timer
systemctl list-timers 'sora-*'
```

Set `maximum_mib`, `minimum_free_mib`, worker timeout, retention days, and freshness limits from the archive budget. Rotate old archives under an approved retention policy. The tool counts retention candidates and blocks new backups that would exceed its budget. It does not delete archives. Choose a separate encrypted off-host destination and key recovery process. Record the selected destination in the operator's private backup configuration, transfer only verified archives through the approved encrypted channel, and verify restoration from that destination separately. The local archive remains sensitive and should be on encrypted storage.

To rehearse or recover into a fresh private directory:

```sh
sudo systemctl start sora-ops@restore.service
sudo cat /var/lib/sora-ops/backup.json
```

This task selects the latest recorded verified archive. Before launching the
private restore worker, it checks the restore volume's `minimum_free_mib`
reserve and a separate `restore_maximum_mib` budget (defaults to
`maximum_mib` when omitted). The check counts managed restore copies and
abandoned staging files without following symlinks. It reserves twice the
source database bytes plus 1 MiB for the new copy and SQLite working space.
This is an admission estimate, not a filesystem quota: concurrent disk use,
large schema migrations, inode exhaustion, and writes outside managed restore
directories can still cause a failure. Size the volume accordingly.

A refusal records `restore_failed` without replacing the prior restore
reference, touching the live database, or removing any copy. For
`restore_capacity`, review free space and existing copies under the owner's
retention policy, then retry explicitly. An inventory larger than 10,000
entries or an unexpected file type stops the restore rather than guessing at
available capacity. The worker still re-verifies integrity and revokes
sessions on a fresh copy. Use the [Phase 11 restore commands](SORA_BACKUP_RESTORE.md) to select another generation. Keep the live database unchanged while validating the copy. Any cutover requires explicit approval, matching `MY_AGENT_DB` and operations TOML, a stop window, and fresh sign-in verification.

## Future VPS upgrades, rollback, and incidents

1. Record `readlink -f /opt/sora/current`, the Git SHA, unit/proxy revisions, and the database location. Stage a verified new release with pinned dependencies, its matching configs, and sufficient space. Run configuration validation.
2. Run a quiesced backup and verify the recorded archive before changing the release. Pause the backup timer during the upgrade. Stop both services, then switch the `current` symlink atomically using the [deployment runbook](SORA_VPS_DEPLOYMENT.md).
3. Start the app and proxy in order. Verify private HTTPS liveness, readiness, anonymous request rejection, owner sign-in, saved data, streaming and cancellation. Check the next internal monitor sample.
4. If checks fail, preserve diagnostics and stop both units. Restore the previously recorded code/config pointers and keep the database path if compatible. Validate health and auth again. Preserve both data paths if a separate restore is required. Re-enable the schedule only after verification.
5. During a provider outage, inspect the safe stage and error code from the app Journal. Preserve the existing archive schedule if readiness is healthy and work can quiesce. Diagnose DNS/TLS and upstream status from an approved environment. Do not replay timed-out turns automatically. During disk or database failure, stop accepting traffic when necessary, preserve the original data and archives, and use the verified fresh-directory restore procedure.
