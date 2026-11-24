# Phase 08A security test report

Run date · 23 November 2026, Asia/Dhaka. Scope · recovered source baseline, hardened staging copy and independent extraction of the candidate ZIP.

| Verification | Actual result |
| --- | --- |
| Original ZIP integrity, path and duplicate checks | PASS for all three input archives. The verification archive's manifest matched its contents and all 11 listed checksums passed. The source exports have no independent signed checksum list. |
| Declared baseline | Source archive comment and verification metadata match `8b7f0ab37fdfff9a637d63d9b8c3ffa94a371eef`. The older source upload declares `db170022722698b42d940872e52b523ad3d16203`. Git commit-object provenance is unverified. |
| Recovered baseline suite | 98 passed, 1 skipped. The Unix listener creation probe returned EPERM. |
| Hardened regression suite | 127 passed, 1 skipped. The Unix listener creation probe returned EPERM. |
| Local socket credential coverage | Real socket-pair tests passed, including a protected log record containing the kernel-reported UID. Both endpoints are in the same Linux account. |
| Security regression coverage | Passed role separation, authorization before ledger work, assignment restrictions, quota, worker admission, deadline and frame validation, private event attribution, log bounds, safe directory checks, and redaction. |
| Crash boundary coverage | Passed abrupt-process-exit tests before and after checkpoint publication. The database retained the pre-interruption history. The post-publication mismatch correctly blocked verification. Automatic recovery is open. |
| Dependencies and syntax | Declared packages installed in an isolated venv. `pip check` passed. Python compilation and Bash preflight syntax checks passed. |
| Four-account Parrot acceptance | NOT RUN for all 24 matrix cases. No account or group changes were made. |
| Host throughput and hard-crash durability | NOT RUN on Parrot. Fail-closed process interruption tests do not establish power-loss recovery. |

Regression command from a verified source directory:

```sh
/path/to/venv/bin/python -B -m pytest -q -rs -p no:cacheprovider
```

The JSON in `verification/WORKMODE_RESULTS.json` records the tested counts and the outstanding deployment matrix. See the acceptance report for gating.
