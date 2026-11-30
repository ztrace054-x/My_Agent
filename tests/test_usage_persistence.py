from app.conversation.store import Store, uid
from app.conversation.usage import Attempt
from scripts.usage_baseline import baseline


def test_restart_retains_incomplete_attempt_and_retry_cardinality(tmp_path):
    path = tmp_path / "usage.db"
    store = Store(path)
    cid = store.create()["id"]
    mid, _ = store.reserve(cid, uid(), "private-history-marker", "fixture", "fixture")
    first, retry = Attempt(), Attempt()
    store.begin_attempt(mid, first, 0)
    store.begin_attempt(mid, retry, 1)
    reopened = Store(path)
    with reopened.tx(False) as db:
        summary, = baseline(db)
        assert summary["model_requests"] == 2
        assert summary["unfinished_attempts"] == 2
        assert summary["retries"] == 1
        assert summary["avg_app_ms"] is None
        assert "private-history-marker" not in str([dict(row) for row in db.execute("SELECT * FROM model_usage")])
    reopened.delete(cid)
    with reopened.tx(False) as db:
        assert baseline(db) == []
