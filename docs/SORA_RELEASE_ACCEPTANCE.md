# SORA release acceptance

| Gate | Implemented | Validation and approval scope |
|---|---|---|
| Pinned source and private-data exclusions | Explicit Git-tree allowlist, credential scan, reviewed full SHA | Locally tested and exercised in CI. Verify the remote SHA and diff for the intended candidate. |
| Deterministic archive and manifest | Fixed archive metadata, source-derived timestamp, separate SHA-256 | Locally tested. CI builds twice and compares bytes. Download and verify the selected run artifact against independent trusted source and digest. |
| SBOM and dependency integrity | CycloneDX inventory, PyPI identifiers, recorded wheel hashes, empty npm graph check | Locally tested. CI installs the wheel lock and compares installed versions with the SBOM. A later release needs a fresh advisory review. |
| Artifact rejection | Digest, canonical TAR, pinned source and full inventory verification before extraction | Locally tested and exercised in CI using tampered and incomplete inputs. |
| Clean installation | Verified artifact installer and fresh isolated venv | CI uses Ubuntu 24.04 x86-64 with actual package installation and loopback TLS. The target VPS remains unverified. |
| Upgrade and rollback | Phase 16 baseline, pre-upgrade backup, candidate health and rollback | Synthetic rehearsal runs in CI. Verify the actual release, live data compatibility, and recovery path on the selected VPS before activation. |
| Production approval | Existing provisioning and acceptance procedures | VPS purchase, network and TLS, secret provisioning, deployment, production publication, and release tags require owner approval. |

Record the full commit, artifact SHA-256, completed push and PR workflow URLs, review status, and on-host evidence before accepting a production release. [Release engineering](SORA_RELEASE_ENGINEERING.md) · [Production acceptance](SORA_PRODUCTION_ACCEPTANCE.md)
