# Phase 08A Parrot Linux runbook

Use a private disposable fixture and sanitized observations. The full acceptance run requires an administrator authorized to run commands as four existing non-root Linux accounts. Use distinct service, reviewer, submitter and outsider UIDs. Put only the service and authorized client accounts in the socket group. Start from fresh login groups.

## Verify and prepare

1. Verify the release checksums from the extracted root with `sha256sum -c SHA256SUMS.txt`.
2. Use a verified Git checkout for preflight. From the release root run `bash verification/preflight.sh /opt/my-agent main /opt/my-agent-venv EXPECTED_RELEASE_COMMIT`. Omit the last argument only when checking the original baseline checkout. The source ZIP has no Git history. A preflight check of an archive extraction alone fails.
3. Install the declared dependencies in an isolated virtual environment. The administrator-driven harness executes reviewed code and its interpreter. Place the project, virtual environment and fixture mapping under trusted root-owned paths, without client write access. Use Parrot's `runuser` and Git. The verifier reads Linux POSIX ACL attributes directly. Keep the fixture outside the project checkout. Use absolute paths, without symlinked ancestors.
4. As an authorized administrator, create a dedicated fixture containing a service-owned state directory at `0700` and a separate service-owned socket directory at `2750` with the designated group. Secure the ancestors against writes by the clients and grant traversal as required. The socket path must be absent.
5. Put only the following two regular files in the empty state directory, both owned by the service account with mode `0600`.

```json
{"reviewers":[1202],"submitters":[1203]}
```

The preceding file is `access.json`. Name the next file `scope.json`.

```json
{"allowed_assets":["local"]}
```

6. Record each account's actual UID, primary GID and supplementary groups from a fresh Linux session. Create a root-owned fixture mapping. The values below are examples. `groups` must equal Python's `os.getgroups()` for the corresponding session.

```json
{
  "project": "/opt/my-agent",
  "venv": "/opt/my-agent-venv",
  "state": "/srv/my-agent-acceptance/state",
  "socket": "/srv/my-agent-acceptance/socket/review.sock",
  "socket_gid": 1250,
  "asset_id": "local",
  "roles": {
    "service":   {"uid": 1201, "gid": 1201, "groups": [1201, 1250]},
    "reviewer":  {"uid": 1202, "gid": 1202, "groups": [1202, 1250]},
    "submitter": {"uid": 1203, "gid": 1203, "groups": [1203, 1250]},
    "outsider":  {"uid": 1204, "gid": 1204, "groups": [1204]}
  }
}
```

## Execute

From the verified root with effective administrator authorization, run:

```sh
cd /opt/my-agent
bash verification/run_parrot_acceptance.sh /opt/my-agent-venv phase08a-fixed \
  "$EXPECTED_RELEASE_COMMIT" /etc/my-agent/phase08a-fixture.json
```

This initializes the disposable fixture only, exercises the supplied A1–L4 cases using the current identities, stops and restarts the service, and emits JSON including a status for every case. With `--with-expiry` it waits just over 30 minutes. Omit the option for a shorter run with I3 reported as NOT RUN. Each run requires a new disposable state directory. The harness neither creates accounts nor modifies membership. The automated role requests use synthetic observations and the authenticated API. For the separate interactive reviewer workflow, use the service-pinned client in the reviewer login and perform approval on the terminal.

```sh
/opt/my-agent-venv/bin/python -m app.review_client \
  --socket /srv/my-agent-acceptance/socket/review.sock --service-uid 1201 request.json
```

Normal service launch after initialization uses `python -m app.review_service --state STATE --socket SOCKET --socket-gid GID`. When a stale endpoint exists, verify the listener is stopped and inspect the socket owner and inode in the service account before administrative removal. A replacement endpoint must be left alone.

## Upgrade and recovery

Preserve a verified snapshot of ledger, checkpoint and evidence before upgrade. Prior service requests lack authenticated submitter attribution and cannot enter the hardened review workflow. Preserve their historical ledger entries and resubmit any still-needed work through the correct submitter after upgrading. Approved draft retrieval retains the 30-minute window. Use the recovery ADR when a checkpoint mismatch blocks startup.

The Bengali setup notes and earlier Phase 08 plans in `verification/` document the supplied baseline. Use this runbook for the hardened candidate.
