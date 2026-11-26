# Phase 09B installation and verification

## Runtime

Use **CPython 3.12.14 on Linux x86_64**, matching the verified Phase 08A release comparison baseline. The older project README's Python 3.13.5 statement was historical and did not match the release lock or bundled binary wheels. It has been corrected in the current README. Results from another interpreter are supplemental only.

## Offline environment

The Phase 09B advisory package uses only the Python standard library. No dependency was added or changed. The existing MY_AGENT application and full test suite still require the Phase 08A locked dependencies.

From the distribution root, verify the complete Phase 09B file index first. The original `MANIFEST.json` and `SHA256SUMS.txt` are retained Phase 08A baseline metadata; use the Phase 09B index for this complete package:

```bash
sha256sum --strict --quiet -c PHASE09B_SHA256SUMS.txt
python3.12 -I -c 'import sys; assert sys.version_info[:3] == (3,12,14)'
python3.12 -Im venv --copies .venv
.venv/bin/python -Im pip install --no-index --find-links=./wheels --require-hashes --only-binary=:all: -r requirements-linux-cp312.lock
.venv/bin/python -Im pip check
```

Run the isolated Phase 09B tests:

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/test_advisory_contract.py \
  tests/test_advisory_coordinator.py \
  tests/test_advisory_validation.py \
  tests/test_advisory_boundaries.py
```

Run the full existing suite separately:

```bash
.venv/bin/python -B -m pytest -q -rs -p no:cacheprovider
```

Record every failure and skip. The 24 Parrot host cases, unskipped listener/restart test, Ruff, Mypy, and ADR-002 compatibility disposition remain separate Phase 08A release-owner gates.

## No live services

Do not configure API keys, external inference, billing, cloud endpoints, provider fallback, network egress, or production credentials for this phase. The `OfflineFakeTransport` is the only supported transport. It does not send data outside the process.
