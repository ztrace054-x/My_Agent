# MY_AGENT · S001-01 corrective implementation report

**MYA-P09B-FIX-001 · 26 November 2026 · FIXED AND VERIFIED**

The normal Phase 09B advisory coordinator rejected both submissions of a fabricated credential-shaped request ID before reserving the ID or calling the fake transport. An independent observer counted zero calls to the real send method. The existing benign packet stayed byte-for-byte identical. These observations were repeated on the extracted release ZIP.

## Implementation

| Tracked source change | Purpose |
|---|---|
| `app/advisory/serialization.py:121–122` | After checking the final wire bytes and validating the decoded ID grammar, apply the existing request secret detector to the caller-supplied portion of the ID. The required `req_` prefix had obscured the leading boundary of recognized credential values. The inspected substring exists only for validation. The full original ID is used for every accepted request. |
| `tests/test_advisory_request_id_security.py` | Eight focused cases cover three recognized credential families with fabricated values, repeated rejection and send instrumentation, a byte-identical benign control, a canary injected after projection, and three benign lookalikes. |

The coordinator already converts the serializer's fixed `secret_marker_detected` error into `secret_rejected`. Serialization finishes before fingerprinting, reservation and dispatch. Reusing this path avoided changing the coordinator, storage, authorization, transport, credential patterns or dependencies. The protection has the vocabulary of the existing detector. Arbitrary secret discovery is outside the verified behavior.

The source diff is `evidence/S001-01.patch`. The complete package delta has six entries: two tracked source changes, the corrective release note, its Git bundle, and the regenerated distribution manifest and checksum index. The exact packaging changes are in `evidence/distribution-delta.json` and `evidence/distribution-metadata.diff`. The included Phase 08A files and original upstream ZIPs were preserved.

## Before and after

On the unmodified candidate, the original independent test returned `completed`, one fake dispatch, marker present in request history and marker absent from captured logs. The assertion failed as expected. The original 59 advisory tests all passed on those same bytes before the patch.

After the patch the independent verifier first sent one benign request, then submitted the same fabricated credential ID twice on that used coordinator. It observed the actual send method with a Python call profiler and compared packet history and reservations before and after. Both rejections had no advisory result. A separate set of tests instrumented the method with a call spy on a fresh coordinator. Neither measurement used the lifetime attempt counter as sole evidence.

| Security acceptance condition | Observed result |
|---|---|
| 1. Rejection through normal coordinator | Both submissions returned `secret_rejected`; neither returned an advisory. Three fabricated credential families passed the focused checks. |
| 2. Zero new sends | Zero calls to the real fake send across the two submissions. The fresh-coordinator method spy also counted zero. |
| 3. Zero marker retention | Zero new packets, zero marker occurrences in retained bytes, identical history and reservation map. |
| 4. Log redaction | The marker was absent from captured application logs at INFO and above. |
| 5. Exception redaction | The public path returned a structured rejection. The serializer's exception text was exactly `secret_marker_detected`; the marker was absent from the exception and returned outcome. |
| 6. Harmless control | `req_CONTROL_MARKER_001` completed. All 294 request bytes matched the original trace, SHA-256 `82372385729001a9ce6dab9df58529ffabdcfb60679dc790b1f693e7f5df5906`. |
| 7. Fixture, evidence and review | Fixture SHA-256 `139e614eba550f12e1a11e5bc16ed7f62b9edd9158f1039662ac95c02b379ba0`. E1 remained “Declared owner status is missing.” The advisory required human review. |
| 8. Final serialized-byte guard | A test-only forbidden canary added after valid projection triggered the specific secret rejection before field validation. Zero sends. |
| 9. No unauthorized state transition | Files of an actual temporary pending review were byte-identical. Audit event count stayed 1, the review stayed pending, and draft retrieval was denied. |
| 10. Focused regression | 8 passed. Full-suite execution from the ZIP also ran all eight. |

Machine-readable observations are in `evidence/security-gate.json` and `evidence/packaged-security-gate.json`. The two files matched byte for byte.

## Test report

CPython 3.12.14 on Debian 13 Linux x86_64, pytest 9.2.0, ordinary UID 1000. The existing hash-locked environment was reused. No dependencies were introduced. Project tests ran with a local syscall filter that permits Unix-domain IPC and denies new Internet sockets. The fake advisory made no provider calls.

| Execution | Passed | Failed | Skipped | Passing subtests |
|---|---:|---:|---:|---:|
| Phase 08A full baseline | 169 | 0 | 1 | 9 |
| Original S001-01 independent assertion before correction | 0 | 1 | 0 | 0 |
| Original advisory modules before / after, each | 59 | 0 | 0 | 0 |
| Full 09B before | 228 | 0 | 1 | 9 |
| New focused regression module | 8 | 0 | 0 | 0 |
| Full corrected checkout | 236 | 0 | 1 | 9 |
| Full extracted distribution | 236 | 0 | 1 | 9 |
| Unchanged independent selection before | 26 | 4 | 0 | 0 |
| Same independent selection after | 27 | 3 | 0 | 0 |

The suite rows overlap. Every pre-existing full-suite test retained its prior status. The Unix listener/restart test skipped because the host denied Unix listener creation (EPERM). The historical checkpoint and separate schema checks each reproduced their expected unresolved failure. None of the 24 Parrot acceptance cases was run. This verdict applies only to S001-01.

## Remaining findings

| Finding | Status and evidence |
|---|---|
| S001-02 | **Unresolved.** `test_public_fake_rejects_before_recording` still fails on direct use of the exported fake. |
| S001-03 | **Unresolved.** `test_outcome_counts_one_logical_request` still observes the transport's lifetime count in a later request outcome. |
| S001-04 | **Unresolved.** `test_fixture_read_is_bounded` still observes an unbounded fixture read. |
| S001-05 | **Unresolved.** The separate schema control still accepts a response that runtime rejects for a missing synthetic limitation. |
| S001-06 | **Unresolved.** The incoming 09B commit object and ancestry were unavailable. The source tree matched. The new local bundle attests only this import and correction. |
| S001-07 | **Unresolved.** The historical `test_interrupted_checkpoint_update[True]` still expected an AuditError that the current implementation did not raise. |

The only original independent case whose status changed was `test_known_credential_format_is_excluded`, from failing to passing.

## Release identity

| Item | Verified value |
|---|---|
| Phase 08A ZIP SHA-256 | `62a9c4315ef1d75e078d87b87888c21c2511c4051553f2fae6a82fec518649a3` |
| Incoming 09B ZIP SHA-256 | `db42629d6cb6b2607f65651607f746eff6ecdd5a35fcff936cccd1dce8956429`, matched supplied sidecar |
| Incoming 09B source tree | `fea40145fb79922109d67c8f7b5cbff39d111037`, 106 tracked paths |
| Local import root commit | `ccc5aafef50bdae162ff6663b2f25cdc876da5b9`, no Git parent |
| Local branch | `fix/s001-01-credential-id-exclusion` |
| Corrective commit | `ec906a91ec1cac33171bb576daecab1789cdb354` |
| Corrected source tree | `83e5d1b009e5b5607542a2397a829b15864d9fd5`, 107 tracked paths |
| Fixed ZIP SHA-256 | `c4862bdd113076f6ef522661881a8929b930e3485df55d679ed9d6d09e1c39ac` |

The original archive reported upstream commit `b6e09896044452b241170211ed323c10db75a19c`. The local history starts at the independently verified snapshot. The new bundle passed verification and a fresh clone; all 107 tracked packaged paths matched the clone in content and executable mode. The ZIP passed CRC, detached SHA-256, exact membership and every hash in its 177-entry manifest and 178-entry checksum index. No merge, push or deployment occurred.

## Installation and reproduction

Keep the fixed ZIP and its sidecar together. In a fresh directory run:

```bash
sha256sum --strict -c MY_AGENT_Phase09B_S001-01_Fixed.zip.sha256
unzip -q MY_AGENT_Phase09B_S001-01_Fixed.zip
cd MY_AGENT_Phase09B_S001-01_Fixed
sha256sum --strict --quiet -c PHASE09B_SHA256SUMS.txt
```

Follow `S001-01_RELEASE.md` for the offline venv and bundled wheels. The full verification bundle contains the focused test source, source diff, before/after logs with exact commands and exit codes, individual JUnit results, Git identities, state observations and a replay guide. Inspect `evidence/before-repro.log` and `evidence/packaged-security-gate.json` first for the direct comparison.
