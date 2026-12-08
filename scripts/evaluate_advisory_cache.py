"""Measure defensive advisory ranking and cache revisions on synthetic data only."""
import argparse
import os
import platform
import sqlite3
from dataclasses import dataclass
import json
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from app.conversation.retrieval import json_bytes
from app.conversation.vulnerability_intelligence import Cache, FRESH_SECONDS, evidence
from app.conversation.vulnerability_records import Record
from scripts.context_performance import distribution

NOW = datetime(2099, 6, 10, 12, tzinfo=timezone.utc).timestamp()
REV_OLD = "2099-06-08T11:00:00Z"
REV_SUPERSEDED = "2099-06-07T11:00:00Z"
REV_NEW = "2099-06-09T11:00:00Z"
CVES = tuple(f"CVE-2099-{18260 + index}" for index in range(14))
GHSAS = tuple("GHSA-2cfg-jmpq-rv" + tail for tail in ("wx", "xw", "v7", "w8", "x9", "24", "35"))
WEAKNESS = "CWE-9922"
OSVS = tuple(f"PYSEC-2099-{850 + index}" for index in range(7))


@dataclass(frozen=True)
class Case:
    name: str
    query: str
    limit: int
    first: str | None
    expected: frozenset[str]


def fixtures(cache):
    for index, ident in enumerate(CVES[:5]):
        cache.store("nvd", ident, [Record("nvd", ident, status="Analyzed", modified=REV_OLD,
                                         summary="A synthetic component advisory is recorded.")], NOW - 100)
        if index < 4:
            pkg = f"pypi synthetic-package-{index}"
            cache.store("github", ident, [Record("github", GHSAS[index], aliases=(ident,),
                        modified=REV_NEW, status="reviewed", fixes=(f"{pkg}: 4.2",))], NOW - 90)
            cache.store("osv", ident, [Record("osv", OSVS[index], aliases=(ident,),
                        modified=REV_NEW, fixes=(f"{pkg}: 4.4",))], NOW - 80)
    cache.store("kev", "catalog", [Record("kev", ident, kev=True, fixes=("Check vendor guidance",))
                                   for ident in CVES[:4]], NOW - 70)
    cache.store("cwe", WEAKNESS, [Record("cwe", WEAKNESS, status="Stable",
                fixes=("Review the input trust boundary.",))], NOW - 80)

    # Latest publisher revision was fetched before a cached older response.
    cache.store("github", GHSAS[4], [Record("github", GHSAS[4], aliases=(CVES[5],),
                status="withdrawn", modified=REV_NEW, fixes=("pypi synthetic-old-package: 1.2",))], NOW - 50)
    cache.store("github", CVES[5], [Record("github", GHSAS[4], aliases=(CVES[5],),
                status="reviewed", modified=REV_OLD, fixes=("pypi synthetic-old-package: 1.2",))], NOW - 45)
    # Same vendor/native record revised the alias; old alias must not resurface it.
    cache.store("osv", CVES[6], [Record("osv", OSVS[4], aliases=(CVES[6],), modified=REV_OLD,
                summary="Old alias annotation.")], NOW - 60)
    cache.store("osv", OSVS[4], [Record("osv", OSVS[4], aliases=(CVES[7],), modified=REV_NEW,
                summary="Current alias annotation.")], NOW - 30)
    cache.store("nvd", CVES[8], [Record("nvd", CVES[8], status="Analyzed")], NOW + 1)
    cache.store("nvd", CVES[9], [Record("nvd", CVES[9], status="Analyzed")], NOW - FRESH_SECONDS)
    # Invalid/undated publisher revisions fall back to the snapshot time.
    cache.store("github", GHSAS[5], [Record("github", GHSAS[5], aliases=(CVES[10],),
                status="reviewed", modified="not a timestamp", summary="Prior annotation.")], NOW - 90)
    cache.store("github", CVES[10], [Record("github", GHSAS[5], aliases=(CVES[10],),
                status="withdrawn", summary="Undated withdrawal annotation.")], NOW - 60)
    # An expired newer revision must not expose a freshly cached older one.
    cache.store("github", GHSAS[6], [Record("github", GHSAS[6], aliases=(CVES[12],),
                status="withdrawn", modified=REV_OLD)], NOW - FRESH_SECONDS)
    cache.store("github", CVES[12], [Record("github", GHSAS[6], aliases=(CVES[12],),
                status="reviewed", modified=REV_SUPERSEDED)], NOW - 90)
    cache.store("osv", CVES[13], [Record("osv", OSVS[6], aliases=(CVES[13],),
                status="withdrawn", modified=REV_NEW)], NOW - 100)
    cache.store("osv", CVES[13], [Record("osv", OSVS[6], aliases=(CVES[13],),
                modified=REV_OLD, fixes=("pypi synthetic-rollback-package: 2.2",))], NOW - 90)


def case(name, query, limit, first, *expected):
    return Case(name, query, limit, first, frozenset(expected))


CASES = (
    case("fixed-version", f"Which fixed version addresses {CVES[0]}?", 1, "GitHub Security Advisories",
         "GitHub Security Advisories"),
    case("dual-source-version", f"Compare patched version guidance for {CVES[1]}.", 2,
         "GitHub Security Advisories", "GitHub Security Advisories", "OSV"),
    case("bangla-version", f"{CVES[2]} কোন সংস্করণে ঠিক হয়েছে?", 1, "GitHub Security Advisories",
         "GitHub Security Advisories"),
    case("named-osv", f"For {CVES[0]}, use OSV, please.", 1, "OSV", "OSV"),
    case("named-nvd", f"NVD: report the fixed version evidence for {CVES[1]}.", 1, "NVD", "NVD"),
    case("named-kev", f"CISA KEV status for {CVES[2]}", 1, "CISA KEV", "CISA KEV"),
    case("general", f"Public information for {CVES[3]}", 1, "CISA KEV", "CISA KEV"),
    case("weakness", f"Documented mitigation for {WEAKNESS}", 1, "MITRE CWE", "MITRE CWE"),
    case("partial-coverage", f"Which package version is available for {CVES[4]}?", 1, "NVD", "NVD"),
    case("withdrawal", f"Public status of {CVES[5]}", 1, "GitHub Security Advisories",
         "GitHub Security Advisories"),
    case("old-alias", f"Public status of {CVES[6]}", 1, None),
    case("new-alias", f"Public status of {CVES[7]}", 1, "OSV", "OSV"),
    case("future", f"Public status of {CVES[8]}", 1, None),
    case("expired", f"Public status of {CVES[9]}", 1, None),
    case("undated", f"Public status of {CVES[10]}", 1, "GitHub Security Advisories", "GitHub Security Advisories"),
    case("expired-winner", f"Public status of {CVES[12]}", 1, None),
    case("refresh-rollback", f"Public status of {CVES[13]}", 1, "OSV", "OSV"),
    case("no-id", "Which fixed version is documented for an unspecified package?", 1, None),
)


def evaluate(cache, samples):
    cases, times = {}, []
    for request in CASES:
        for i in range(samples + 2):
            start = perf_counter_ns()
            rows = evidence(cache, request.query, request.limit, now=NOW)
            if i >= 2:
                times.append((perf_counter_ns() - start) / 1e6)
        sources = [row["name"] for row in rows]
        cases[request.name] = dict(first=sources[0] if sources else None, expected_first=request.first,
                                   sources=sources, expected=sorted(request.expected),
                                   covered=len(request.expected.intersection(sources)),
                                   expected_count=len(request.expected), context_bytes=json_bytes(rows))
        if request.name in {"withdrawal", "undated", "refresh-rollback"}:
            cases[request.name]["fresh_only"] = (len(rows) == 1 and "withdrawn" in rows[0]["body"]
                                                  and "Source remediation:" not in rows[0]["body"])
        if request.name in {"old-alias", "future", "expired", "expired-winner"}:
            cases[request.name]["fresh_only"] = not rows
        if request.name == "dual-source-version":
            cases[request.name]["conflict_sources_preserved"] = (
                len({row["document"] for row in rows}) == 2
                and any("4.2" in row["body"] for row in rows)
                and any("4.4" in row["body"] for row in rows)
            )
    data = list(cases.values())
    coverage = sum(row["covered"] for row in data)
    denominator = sum(row["expected_count"] for row in data)
    return dict(cases=cases, source_accuracy=sum(row["first"] == row["expected_first"] for row in data),
                total=len(data), coverage=coverage, expected_coverage=denominator,
                stale_rejected=sum(row.get("fresh_only", False) for row in data),
                stale_checks=sum("fresh_only" in row for row in data),
                mean_context_bytes=mean(row["context_bytes"] for row in data),
                latency_ms=distribution(times))


def incremental(cache):
    key = CVES[11]
    rows = [Record("osv", f"PYSEC-2099-{950 + i}", aliases=(key,), summary=f"Synthetic note {i}.")
            for i in range(12)]
    cache.store("osv", key, rows, NOW - 100)
    with cache.connect(write=True) as db:
        db.execute("CREATE TABLE fixture_writes (operation TEXT)")
        for action in ("insert", "delete"):
            db.execute(f"""CREATE TRIGGER fixture_{action} AFTER {action} ON records
                          WHEN {'NEW' if action == 'insert' else 'OLD'}.lookup='{key}'
                          BEGIN INSERT INTO fixture_writes VALUES ('{action}'); END""")
    cache.store("osv", key, rows, NOW)
    with cache.connect() as db:
        writes = db.execute("SELECT count(*) FROM fixture_writes").fetchone()[0]
    return dict(unchanged_record_row_writes=writes, refreshed_records=len(cache.lookup(key, NOW)))


def benchmark(samples):
    with TemporaryDirectory(prefix="sora-intel-eval-") as directory, patch.dict(os.environ, {}, clear=True):
        cache = Cache(Path(directory) / "cache", create=True)
        fixtures(cache)
        return dict(mode="offline", suite_version=1, python=platform.python_version(),
                    sqlite=sqlite3.sqlite_version, samples_per_case=samples, warmups_per_case=2,
                    **evaluate(cache, samples), **incremental(cache))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
