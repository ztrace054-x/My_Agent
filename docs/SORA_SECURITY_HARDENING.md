# SORA Phase 13 security hardening

## Credential handling

Keep Gemini and Groq keys in the dedicated service account’s secret configuration. Use the owner initialization prompt for passwords. Keep owner, conversation, and backup SQLite files private. The TLS proxy should preserve the expected Host and Origin, normalize Cookie into a single header, and omit Cookie, Authorization, and bodies from logs. SORA generates its own request IDs.

Before pushing, stage the intended changes and run:

```sh
python -I scripts/check_committed_secrets.py
python -I scripts/check_committed_secrets.py --history
```

The first command scans indexed Git objects. The workflow also runs it against the checked-out index. The second command scans objects reachable from the repository’s local refs. For a review of advertised remote history, run it from a freshly fetched bare mirror. Results contain only the Git object ID and detection rule. The Phase 13 baseline scan of 412 GitHub-mirror objects returned zero matches for the supported formats. Custom formats, encrypted or encoded material, unreachable objects, inaccessible refs, provider consoles, service environments, and backups require separate review. A passing result does not prove the absence of credentials.

### Rotation after suspected exposure

1. Revoke exposed API keys or GitHub tokens at their issuer and review recent activity there. Create a replacement with the minimum scope required. Update the private service configuration and restart SORA using the [operations runbook](SORA_OPERATIONS.md).
2. For possible session exposure, run `python -m app.conversation.auth revoke` against the intended `MY_AGENT_DB` as the service user. Confirm the old session is rejected and sign in afresh.
3. If the owner password or its verifier may have been exposed, revoke sessions and restrict ingress. The current owner CLI supports initialization and session revocation. Arrange a separately approved owner-password rotation that preserves the conversation database and verified backups.
4. Record affected credentials by issuer and identifier or fingerprint. Keep their values out of tickets, CI output, command arguments, and logs. If a credential was committed, treat it as exposed even after a later commit removes it. Any history rewrite requires separate approval.

## Dependencies and workflow

The Phase 13 audit queried OSV for all 42 exact Python pins from `requirements-linux-cp312.lock` and received zero matches. This is a point-in-time check of published package advisories. CI installs binary wheels with `--require-hashes`, uses the explicit PyPI index, and checks the installed dependency graph. The browser manifest and lock contain zero npm dependencies. Its pinned Node.js 24.22.3 is an official LTS security release. Python and Node releases, advisories, and package hashes should be reviewed when updating a pin. [OSV batch API](https://google.github.io/osv.dev/post-v1-querybatch/) · [Node.js 24.22.3](https://nodejs.org/en/blog/release/v24.22.3)

There is one workflow. It runs on named branch pushes and ordinary pull requests, with read-only repository contents, checkout credential persistence disabled, live provider tests disabled, and no provider keys, artifact upload, or privileged follow-up trigger. The two official actions use full immutable commit SHAs for their Node.js 24 releases. CI uses CPython 3.12.16, which supersedes 3.12.14 with standard-library security fixes and uses the same CPython 3.12 wheel lock. Review workflow and dependency changes in PRs before accepting them. [Checkout v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1) · [Setup Python v7.1.0](https://github.com/actions/setup-python/releases/tag/v7.1.0) · [Python 3.12.16](https://www.python.org/downloads/release/python-31216/)

The Dependabot configuration prepares weekly GitHub Actions version proposals once the configuration is on the default branch. Audit Python pins and regenerate wheel hashes together when updating the lock. An automatic change to the loose Python manifest would leave the CI lock unchanged. The empty npm dependency graph requires no npm package update job. [Dependabot configuration](https://docs.github.com/en/code-security/how-tos/secure-your-supply-chain/secure-your-dependencies/configure-version-updates)

## Repository settings observed

| Control | GitHub API observation |
|---|---|
| Visibility and default branch | Private repository, default branch `main`. |
| Protection, required checks and reviews, force-push policy | Branch API reports `protected: false` for `main` and the Phase 12 branch. Branch-protection and ruleset endpoints returned a private-repository plan restriction. No enforcement of required checks, required reviews, or force-push restrictions was verified. |
| Secret scanning and push protection | GitHub reports secret scanning disabled. Repository-level push protection was not verified as enabled. The Git object scan runs locally or after a push in CI. |
| Dependabot alerts and updates | GitHub reports alerts disabled and the endpoint also requires a scope not available to the audit. The version-update config in this branch does not activate alerts. |
| Actions policy | Actions are enabled, repository policy allows all actions, default token permissions are read-only, and Actions approval of PRs is disabled. The checked-in workflow uses the two pinned official actions. |

If the account plan supports it and the owner approves, configure required CI and reviews, prohibit force pushes, enable private-repository secret scanning and push protection, and enable Dependabot alerts. Verify each setting afterward. Keep the repository private. [GitHub push protection](https://docs.github.com/en/code-security/how-tos/secure-your-secrets/prevent-future-leaks/enable-push-protection)

## Application boundaries

The HTTP parser rejects ambiguous Host, Origin, CSRF marker, owner cookie, and JSON framing. JSON bodies require one decimal Content-Length, the complete declared body, UTF-8, and the existing 32 KiB limit. HTTP parser errors use a fixed response and omit Python implementation details. Existing owner initialization, scrypt verification, single-session rotation and expiry, revocation, and stream reauthorization remain in use. Existing inference and HTTP limits, login throttling, and cloud context approval still apply. The global login budget can temporarily deny owner sign-in if an untrusted client can reach the login route. Keep access scoped to the trusted workstation or private ingress.
