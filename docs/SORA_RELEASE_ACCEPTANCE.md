# SORA release candidate and owner handoff

**Disposition:** Revision-bound handoff, not a published release or VPS approval.
Select evidence for the exact candidate; passing CI does not certify an installation
or live-model quality.

## Verified main baseline: PR #114

- Source: [`8acd5718cc2bb4f6ae32a94280d84c427bfb564d`](https://github.com/ztrace054-x/My_Agent/commit/8acd5718cc2bb4f6ae32a94280d84c427bfb564d), merge of [PR #114](https://github.com/ztrace054-x/My_Agent/pull/114).
- Post-merge [backend and frontend CI](https://github.com/ztrace054-x/My_Agent/actions/runs/49524785659)
  and [release validation](https://github.com/ztrace054-x/My_Agent/actions/runs/49524785609)
  succeeded at that SHA.
- Use [CI artifact 16869648761](https://github.com/ztrace054-x/My_Agent/actions/runs/49524785609/artifacts/16869648761),
  `sora-release-candidate-49524785609-1`. The independently verified inner
  `sora-rc.tar.gz` SHA-256 is
  `0d31407d1a59df19947dd024286c21a1a122dabe65edcd72c88f9160c45b3493`.
  GitHub lists expiry at **2026-12-22 11:02 UTC**. The outer ZIP digest is not
  the inner archive digest. After expiry, build from the same pinned source
  using the procedure below and independently verify the newly built archive.
- Authenticated Chromium acceptance on the exact archive used synthetic state
  and scripted providers. Owner sign-in, live provider quality, native voice,
  external MCP and VPS operation require separate evidence. Verify the current
  local process and readiness rather than inferring them from an installed
  manifest or from this archive check.

## Historical candidate and evidence: PR #81

- Source: [`d19a30c93566e0de7fe3e0574f2927fa7ff55661`](https://github.com/ztrace054-x/My_Agent/commit/d19a30c93566e0de7fe3e0574f2927fa7ff55661)
  on `main`, the merge of [PR #81](https://github.com/ztrace054-x/My_Agent/pull/81).
- [Release validation](https://github.com/ztrace054-x/My_Agent/actions/runs/48348034775)
  passed for that commit: two byte-identical builds, source and archive
  verification, locked installation and SBOM comparison, loopback TLS,
  and synthetic install, upgrade, backup, restore and rollback rehearsal.
- [PR #81 backend and frontend CI](https://github.com/ztrace054-x/My_Agent/actions/runs/48346865113)
  passed. The tested PR head and merge commit have the same Git file tree.
  In the [separate post-merge CI run](https://github.com/ztrace054-x/My_Agent/actions/runs/48348034817),
  backend regression and frontend regression passed, including the
  frontend rebuild and committed asset comparison.
- [Temporary CI artifact](https://github.com/ztrace054-x/My_Agent/actions/runs/48348034775/artifacts/16306149807):
  `sora-release-candidate-48348034775-1`. Includes `sora-rc.tar.gz` and its
  SHA-256 sidecar. GitHub lists expiry at **2026-12-16 16:22 UTC**. The outer
  Actions ZIP digest is not the inner TAR digest. Record the approved inner
  digest and the full source SHA. After expiry, follow the documented
  pinned-source build procedure rather than using an unverified mirror.
- **Local acceptance**, recorded in [PR #81](https://github.com/ztrace054-x/My_Agent/pull/81):
  the verified [PR #80](https://github.com/ztrace054-x/My_Agent/pull/80)
  archive reproduced the Models selection race. The rebuilt #81 candidate
  passed the delayed-refresh browser regression and authenticated loopback
  checks for cancellation, provider recommendations, artifact previews and
  vision consent, private planning, read-only MCP approvals, knowledge pack
  lifecycle, and defensive reporting. Fixture providers and scripted MCP
  were used. Headless Chrome confirmed unavailable native voice controls
  stayed disabled; it did not exercise installed speech.

The evidence above is pinned to the named revisions. For any other candidate
record its full SHA, artifact digest, workflow results and outstanding gates.
Do not relabel this artifact as a package of a later commit.

## Release-bound offline browser gate

Run the gate from a trusted SORA checkout with Python 3.12, the candidate's
pinned Node version and sandboxed headless Chromium available. Supply the
reviewed Git SHA, the manifest branch label and the approved inner archive
digest. For a locally built candidate, record the checksum returned by the
[source-bound builder](SORA_RELEASE_ENGINEERING.md#build-and-inspect).

```sh
python3.12 -I web/qa/release_browser.py --commit "$APPROVED_SHA" \
  --branch "$SOURCE_BRANCH" --archive "$RC_ARCHIVE" --sha256 "$APPROVED_DIGEST"
```

Use `--chrome` or `--node` to select an executable. The launcher verifies the
archive with the release verifier, then starts the authenticated QA fixture
with Python imports confined to the extracted application. Chromium loads
the application with its cache and service workers bypassed. The gate compares
the actual module responses for `app.js` and `live.js` with the verified
manifest. A separate extraction with an altered `app.js` must be rejected
before login or chat dispatch. A browser that fails to start fails the gate.

The clean extraction uses a fresh profile, a synthetic owner and a temporary
SQLite database. The gate covers unauthorized and invalid-origin mutation,
explicit remember before and after opt-in, automatic private capture after
an admitted chat turn, and disconnected recall via Enter and Send in drafts
and existing chats. It checks that recall clears on reload and produces
zero chat writes or adapter calls. It also checks streamed output across
delayed history, failed snapshots and an SSE reconnect, then verifies
cancellation, duplicate request handling and the next turn. A consented
scripted provider payload must contain the shared Memory marker and exclude
the private marker. Missing or mismatched provider consent must block
dispatch. All provider responses are scripted.

Desktop and narrow checks retain oversized drafts, compare accepted Unicode
text with the request and saved history, and replay an interrupted reply.
In default, Reasoning and Research modes a U+FEFF-prefixed `/kb` command
must reach the server unchanged. An empty knowledge base must produce the
insufficient-evidence reply without a provider attempt.

Record the launcher output with the candidate evidence. The browser gate
runs locally and supplements the release CI rehearsal. Owner-device and
live checks require separate evidence. To roll back this gate, revert its QA
launcher, checks, fixture and documentation changes. No application or
database rollback is required.

## What is supported

| Area | Supported | Boundary |
|---|---|---|
| Local-first workspace | Owner login, saved chats, scoped Memory and project planning, Knowledge Base search and approved knowledge packs | Local search and review work without inference. Model chat, synthesized `/kb` and Deep Research require a provider. Readiness does not test the provider. |
| Model-assisted work | Gemini and GroqCloud text; optional OpenAI text, and separately opted-in PNG vision for an approved model profile | No automatic switching or retry. External context or image transmission requires its own approval. Recommendations are local previews, not provider connectivity tests. |
| Defensive review | Written scope and Rules of Engagement, approved local inspection, imported evidence, advisory-cache triage, owner-reviewed findings and report export | No active target testing or report submission. Cached matches and candidate fixes do not establish impact or remediation. |
| Voice and MCP | On-device English/Bengali dictation and local playback when available; opt-in workspace-bound MCP discovery and read-only resources | No external voice fallback. MCP is disabled by default, does not execute remote tools, and supports only its documented stateless Streamable HTTP subset. |

See the [workspace UI guide](../web/README.md), [backend guide](SORA_BACKEND.md),
[security workspaces](SORA_SECURITY_WORKSPACES.md), and
[offline workflow notes](SORA_OPERATIONS.md#work-without-a-model-provider).
Use the reviewed source checkout for references not bundled in the archive.

## Install and configure

1. Use a trusted checkout of the reviewed Git object and obtain the approved
   archive digest independently from trusted CI or the owner. Follow
   [release verification and extraction](SORA_RELEASE_ENGINEERING.md#integrity-and-authenticity)
   before running any extracted code. Verify the commit, branch label and
   archive digest together. A matching sidecar alone does not authenticate
   the package. The lock-derived SBOM is not a current advisory scan.
2. For local use, create a Python 3.12 venv and install
   `requirements-linux-cp312.lock` with
   `python -m pip install --require-hashes --only-binary=:all: -r requirements-linux-cp312.lock`.
   Use a private `MY_AGENT_DB` path and an OS account dedicated to the service.
   For a **new** state directory only, run `python -m app.conversation.auth init`
   with a password of at least 15 characters. Start
   `python -m app.conversation.server` and open `http://127.0.0.1:8001`.
   The bundled UI requires no Node installation. The install target exercised
   by release CI was Ubuntu 24.04 x86-64.
3. Keep provider keys and configuration in the private service environment,
   outside Git, chat, the browser and the archive. Start locally without
   provider credentials if you only need deterministic workflows. Use
   [provider setup and budgets](SORA_PROVIDER_ROUTING.md#owner-configuration)
   for optional inference. OpenAI requires explicit opt-in and confirmation
   of no-cost use. The supplied **managed VPS preflight is Gemini-only**;
   ordinary loopback provider support does not imply managed VPS support.

## Backup, recovery, and VPS prerequisites

- Before any approved update or cutover, stop the proxy, service, supervisor
  restarts and other writers. [Create and verify a quiesced backup](SORA_BACKUP_RESTORE.md#backup-and-verification)
  of the SQLite database and auth pair in a fresh private path outside Git.
  Keep verified, encrypted off-host copies. Protect environment, credentials,
  original source files and other out-of-database state separately.
- [Restore to a fresh private path](SORA_BACKUP_RESTORE.md#restore-and-cutover)
  with the original and backup preserved. A restore revokes copied sessions
  and marks interrupted streams without replaying provider requests. Verify
  old-session rejection, new owner login, representative history, Memory
  and Knowledge Base data in isolation. Roll back code and config only
  after checking database compatibility and accounting for post-cutover writes.
- Before authorizing [VPS provisioning](SORA_VPS_PROVISIONING.md), check Ubuntu
  24.04 x86-64, private ingress and trusted TLS, admin key and tested
  recovery console, dedicated service account, filesystem locking and
  disk headroom for WAL, backups and a fresh restore. Validate Nginx,
  systemd, the private socket, CPU/memory limits, off-host backup access
  and [monitoring and timers](SORA_24_7_OPERATIONS.md). No public listener
  or production data transfer is approved by this checklist.

## Owner acceptance still pending

| Gate | Evidence to record |
|---|---|
| Live providers | Run the [optional live rubric](SORA_AGENT_EVALUATION.md#optional-owner-run-live-evaluation) with synthetic context and separate destination approval. For each provider/model actually intended for use, confirm free quota, text streaming, cancellation and citations. If vision is intended, separately approve one synthetic PNG. Stop on quota or auth errors, without retry or fallback. |
| Native voice | On the intended browser/OS and trusted origin, verify installed English/Bengali recognition and local playback independently. Review dictation as a draft before sending; verify missing language packs or permission leave only the affected control disabled. |
| MCP interoperability | If needed, use one explicit [owner-approved server and resource](SORA_MCP.md#use-the-authenticated-workspace-api). Confirm the pinned endpoint's TLS, supported protocol, separate discovery and read approvals, and rejection outside that workspace or resource allowlist. Do not send private workspace data. |
| VPS acceptance and recovery | Use the [production checklist](SORA_PRODUCTION_ACCEPTANCE.md#owner-run-acceptance-for-the-reviewed-candidate) on the intended host or equivalent staging. Record private ingress, TLS, readiness, browser login/SSE, resource controls, backup verification, isolated restore and rollback. Confirm timers and alert destination. |

Log the tested SHA, approved inner archive SHA-256, date, environment,
pass/fail or explicitly out-of-scope status, and redacted evidence. Do not
paste secrets, session cookies, or private logs into a PR. Unavailable
features stay disabled; synthetic acceptance is not production approval.
Only the owner can approve activation, tagging, or publication.
