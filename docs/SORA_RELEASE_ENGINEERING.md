# SORA release engineering

The release validation workflow runs for relevant changes on main and produces a temporary release candidate from the reviewed Git commit. It checks out the pull-request head for PR runs and the push SHA for branch runs. The required inputs are a full commit SHA, the source branch label, and the reviewed repository containing that object. A branch label in an archive is descriptive. Independently verify the branch tip and reviewed commit before approval.

## Build and inspect

Use the reviewed checkout. The CI environment uses Ubuntu 24.04 x86-64 and CPython 3.12.16. Run these commands from the trusted release tooling, with a fresh output path outside the checkout.

```sh
python -m deploy.sora.release --commit "$APPROVED_SHA" --branch "$SOURCE_BRANCH" \
  build --output "$RC_OUTPUT"
cd "$RC_OUTPUT"
sha256sum --check sora-rc.tar.gz.sha256
```

The builder reads exactly the tracked paths in `deploy/sora/release-files.txt` from the pinned Git tree with replacement refs disabled. The inventory includes application and schema code, templates, web source and built assets, both dependency locks, deployment tooling, and selected runbooks. Review changes to this file as release-policy changes. The current working tree, Git metadata, local provider environment, conversations, SQLite files, backups, private keys, logs, caches, virtual environments, and temporary tests never supply packaging input. The builder also checks path types and known credential formats and requires blank credential assignments in environment examples. These checks cannot detect arbitrary private text committed into an allowed source file. Review the allowlist and source diff before approval.

The archive uses sorted USTAR members, fixed modes, zero owner/group IDs, Git commit time for file times, and a gzip header with no original filename and timestamp zero. `build_timestamp` is the UTC commit timestamp from `SOURCE_DATE_EPOCH`, so two builds of the same commit, branch label, and toolchain produce identical bytes. The current builder and Python version are pinned through source and CI. Git and zlib versions are recorded. Reproducing byte-for-byte across different toolchains requires matching their behavior and recorded versions. Web assets are taken from the reviewed commit. Node is required only to rebuild them.

## Manifest and SBOM

`release-manifest.json` records the release identifier, full SHA, branch label, UTC reproducibility timestamp, runtime requirements, tooling versions, SHA-256 of both lockfiles, and the full file inventory with sizes and hashes. Its inventory covers the SBOM. The external archive checksum covers the manifest and all packaged bytes.

`sbom.cdx.json` is CycloneDX 1.6 JSON generated with the pinned source builder and Python standard library. It records the 42 Python distributions in the lock, including test dependencies, their exact versions, PyPI package URLs and wheel hashes. Three top-level requirements are identified as direct. The remaining pins are classified as transitive relative to that declaration. The root dependency edges are included. Transitive edges, licenses, interpreter and OS package dependencies outside the named build tools, and third-party action internals are outside this lock-derived inventory. The web lock has zero npm dependencies. The builder rejects an unknown Node graph so it cannot silently produce an incomplete SBOM for a future dependency change. [CycloneDX specification](https://cyclonedx.org/specification/overview/)

The approved list was checked against OSV on 29 November 2026. It returned no matching advisories for the 42 pinned distributions. The SBOM describes installed versions and does not claim that the components are vulnerability-free. Repeat advisory and OS reviews before activation. Binary wheel installation uses the explicit PyPI index, requires pinned hashes and rejects source distributions. A changed or unavailable approved wheel fails installation rather than selecting another build. [OSV batch API](https://google.github.io/osv.dev/post-v1-querybatch/)

## Integrity and authenticity

Use an approved commit and archive digest obtained through the authenticated CI run or a separate trusted approval channel. The checksum packaged alongside an archive is convenient for transport checks. Anyone able to replace an archive can generate a new checksum. The verifier independently reads the pinned Git objects, requires matching file bytes and metadata, regenerates the SBOM and manifest, and checks the canonical tar stream. Treat the Git object and digest approval as part of provenance. GitHub artifact attestations require plan eligibility for private repositories. This workflow uses read-only contents permissions and grants no OIDC or attestation-write permissions. It uploads the verified archive and checksum for seven days and creates no release or tag. [GitHub artifact attestation eligibility](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations)

```sh
python -m deploy.sora.release --repo "$REVIEWED_REPO" --commit "$APPROVED_SHA" \
  --branch "$SOURCE_BRANCH" verify --archive "$RC_ARCHIVE" --sha256 "$APPROVED_DIGEST"
```

The verifier rejects archive digest mismatch, oversized payloads, path traversal, links, duplicate entries, noncanonical tar metadata or trailing data, missing or extra files, and mismatches in source, policy, manifest, SBOM or locks. The optional `extract` command performs the same checks and requires a fresh directory. Run the verifier from trusted tooling independent of the unverified archive. Do not execute code from an extracted archive before verification.

## Installation, upgrade and rollback

The CI rehearsal installs the verified artifact into a clean venv, compares installed distributions against the SBOM, and boots the installed source over the actual private socket and a loopback TLS proxy with synthetic owner state. It verifies readiness, owner login, conversation writes, SSE, and graceful shutdown. The Phase 16 baseline is booted first, a completed turn is saved, and a quiesced backup is verified before the release switch. The candidate reads the same history, then the previous application is started again without changing the database path. The rehearsal also verifies partial turn recovery and that a fresh restore revokes copied sessions. No real provider requests are made.

On a later approved Ubuntu VPS, use the verified Phase 16 provisioning procedures and the Phase 17 `install-artifact` command from a trusted checkout. This verifies the archive and builds the venv before the release can be selected.

```sh
sudo /usr/bin/python3.12 -m deploy.sora.provision --apply install-artifact \
  --source "$REVIEWED_REPO" --commit "$APPROVED_SHA" --branch "$SOURCE_BRANCH" \
  --archive "$RC_ARCHIVE" --sha256 "$APPROVED_DIGEST"
```

Keep secrets outside the release. During an approved maintenance window, verify the previous release and config, run the existing quiesced backup workflow, and review database compatibility before activating the candidate. Check TLS, readiness, owner login, stored history, and SSE afterward. On failure, follow the reviewed rollback procedure to switch code and configuration while preserving the database. Use a fresh restore destination if data recovery is separately approved. [Provisioning commands and rollback](SORA_VPS_PROVISIONING.md) · [Backup and restore](SORA_BACKUP_RESTORE.md)

The rehearsal establishes local and CI behavior. Validate the production Ubuntu image, permissions, private network, certificates, provider readiness, locked dependency retrieval, backup capacity and on-host recovery before approval. [Release acceptance](SORA_RELEASE_ACCEPTANCE.md)
