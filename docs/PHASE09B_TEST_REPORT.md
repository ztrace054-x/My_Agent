# Phase 09B test report

**Execution date:** 26 November 2026
**Available interpreter:** CPython 3.13.5, Linux x86_64
**Required comparison interpreter:** CPython 3.12.14 (not installed in this execution environment)

## Phase 09B contract tests

**Result: 59 passed.**

Command:

```bash
HOME=/root PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider \
  --cov=app.advisory --cov-report=term-missing \
  tests/test_advisory_contract.py \
  tests/test_advisory_coordinator.py \
  tests/test_advisory_validation.py \
  tests/test_advisory_boundaries.py
```

Result: **59 passed**. Line coverage for `app.advisory`: **91%** under CPython 3.13.5. This is supplemental test evidence, not CPython 3.12.14 runtime acceptance.

Coverage by module:

| Module | Coverage |
|---|---:|
| `__init__.py` | 100% |
| `contracts.py` | 100% |
| `coordinator.py` | 97% |
| `errors.py` | 100% |
| `fixtures.py` | 82% |
| `identity.py` | 100% |
| `security.py` | 94% |
| `serialization.py` | 86% |
| `transport.py` | 87% |
| `validation.py` | 89% |

The tests cover registered fixture validation and digest tampering; typed projection; final serialized-byte checks; allowed and forbidden markers; zero-send rejection; request/response size limits; malformed, truncated and duplicate-key JSON; extra/tool/command/approval/authorization fields; unknown evidence references; unsupported inference codes; invalid confidence and uncertainty; timeout/failure/no-fallback; duplicate and concurrent request IDs; identity separation and uncertainty; provenance; and approval-service isolation.

## Existing Phase 08A regression subset

The same six existing test modules were run against the Phase 08A baseline checkout and the Phase 09B branch, under the same available CPython 3.13.5 interpreter and controlled root home (`HOME=/root`):

| Checkout | Passed | Skipped | Subtests passed | Failed |
|---|---:|---:|---:|---:|
| Phase 08A baseline | 84 | 3 | 9 | 0 |
| Phase 09B branch | 84 | 3 | 9 | 0 |

The selected modules were `test_acceptance_identity.py`, `test_checkpoint_lock.py`, `test_durable_review.py`, `test_initialization.py`, `test_k1_result.py`, and `test_phase08a.py`. The matching results show no regression in this subset; they do not replace the full suite or host acceptance.

## Full-suite and environment limitations

- The full existing pytest suite could not be collected: six test modules fail import because `langgraph` is not installed in the execution environment. No full-suite pass is claimed.
- A non-root sandbox attempt produced 84 passes and 3 failures in existing Phase 08A listener/service-path tests due to host filesystem/service permission behavior. A separate root run with a trusted `HOME=/root` passed the selected subset with the three existing host-dependent skips.
- An initial root run using the container's default `/home/oai` home produced two path-ownership failures. Re-running with a root-owned, mode-0700 home resolved those environment-specific failures.
- `python -m compileall -q app tests verification` passed under CPython 3.13.5.
- Python 3.12 grammar parsing passed for all 14 new Python files. This is parser compatibility only, not runtime testing.
- Both JSON schema files parsed as valid JSON. The project uses its own strict validators; a separate JSON Schema engine was not installed.
- Ruff and Mypy were unavailable. No pass is claimed.
- `pip check` and the complete locked install were not run because the CPython 3.12.14 runtime and LangGraph dependency set were unavailable.

## Release-gate status

Phase 08A remains **NOT ACCEPTED for deployment**. The 24 Parrot host acceptance cases, unskipped listener/restart acceptance, Ruff, Mypy, and historical ADR-002 compatibility disposition remain open. No deployment, merge, or publication was performed.
