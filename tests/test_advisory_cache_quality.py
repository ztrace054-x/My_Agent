from dataclasses import replace

from app.conversation.vulnerability_intelligence import Cache
from app.conversation.vulnerability_records import Record
from scripts.evaluate_advisory_cache import benchmark


def test_offline_source_coverage_staleness_and_refresh():
    report = benchmark(1)
    assert report["source_accuracy"] == report["total"] == 18
    assert report["coverage"] == report["expected_coverage"] == 14
    assert report["stale_rejected"] == report["stale_checks"] == 7
    assert report["unchanged_record_row_writes"] == 0
    assert report["refreshed_records"] == 12
    assert report["cases"]["dual-source-version"]["conflict_sources_preserved"]


def test_incremental_delta_removes_records_and_aliases(tmp_path):
    cache = Cache(tmp_path / "cache", create=True)
    key = "CVE-2099-81234"
    old_alias = "CVE-2099-81345"
    new_alias = "CVE-2099-81456"
    changed = Record("osv", "PYSEC-2099-183", aliases=(key, old_alias), summary="Prior text.")
    unchanged = Record("osv", "PYSEC-2099-184", aliases=(key,), summary="Stable text.")
    removed = Record("osv", "PYSEC-2099-185", aliases=(key,), summary="Retired text.")
    cache.store("osv", key, [changed, unchanged, removed], 1000)
    cache.store("osv", key, [replace(changed, aliases=(key, new_alias)), unchanged], 1050)
    assert cache.lookup(old_alias, 1050) == []
    assert {row["id"] for row in cache.lookup(key, 1050)} == {changed.id, unchanged.id}
    assert [row["id"] for row in cache.lookup(new_alias, 1050)] == [changed.id]
    # Older databases retain read compatibility before the first index-creating refresh.
    with cache.connect(write=True) as db:
        db.execute("DROP INDEX records_source_native")
    assert [row["id"] for row in Cache(tmp_path / "cache").lookup(new_alias, 1050)] == [changed.id]


def test_offline_refresh_cannot_renew_a_rollback(tmp_path):
    from app.conversation.vulnerability_intelligence import FRESH_SECONDS, refresh
    from scripts.evaluate_advisory_cache import NOW, REV_OLD, REV_SUPERSEDED

    cache = Cache(tmp_path / "cache", create=True)
    key = "PYSEC-2099-242"
    cache.store("osv", key, [Record("osv", key, status="withdrawn", modified=REV_OLD)], NOW - FRESH_SECONDS)

    def delayed(source, ident):
        assert (source, ident) == ("osv", key)
        return {"id": key, "modified": REV_SUPERSEDED, "summary": "Older synthetic response."}

    assert refresh(cache, key, ("osv",), download=delayed, clock=lambda: NOW) == {"osv": "stale_response"}
    assert cache.lookup(key, NOW) == []
    assert cache.lookup(key, NOW - 1)[0]["status"] == "withdrawn"
