import sqlite3
from threading import Event, Thread

from app.conversation.engine import Engine
from app.conversation.providers import ProviderRouter
from app.conversation.store import Store
from scripts.evaluate_failure_recovery import FixtureProvider, benchmark, terminal_events


def test_independent_fault_suite_recovers_without_redispatch():
    result = benchmark(1)
    assert result["totals"]["ok"] == result["total"] == 12
    assert result["totals"]["consistent"] == result["total"]
    assert result["totals"]["duplicate_prevented"] == result["total"]
    assert result["cases"]["blocked_queue_head"]["checks"]["tail_progress"] == 1
    assert result["cases"]["unapproved_command"]["checks"]["fixture_model_calls"] == 0
    assert result["live_model_calls"] == result["external_action_calls"] == 0


def test_reconcile_serializes_write_attempts_and_preserves_terminal_row(tmp_path, monkeypatch):
    store = Store(tmp_path / "turns.db")
    provider = FixtureProvider()
    engine = Engine(store, ProviderRouter(provider))
    cid = store.create()["id"]
    mid, _ = store.reserve(cid, "idempotency-fixture", "A local fixture.", "Fixture", "offline")
    entered, release = Event(), Event()
    attempts = []
    actual_finish = store.finish

    def finish(ident, state, error=None, *, text=""):
        attempts.append(ident)
        if len(attempts) == 1:
            raise sqlite3.OperationalError("synthetic disk fault")
        entered.set()
        if not release.wait(2):
            raise RuntimeError("Recovery barrier was not released")
        return actual_finish(ident, state, error, text=text)

    monkeypatch.setattr(store, "finish", finish)
    assert not engine.persist(mid, "completed", None, None, "Durable answer.")
    worker = Thread(target=engine.recover)
    worker.start()
    try:
        assert entered.wait(2)
        engine.recover()  # Must not wait or issue a concurrent terminal write.
        assert attempts == [mid, mid]
        assert engine.readiness(inference=False) == "storage_recovery"
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive()
    assert engine.readiness(inference=False) is None
    assert store.message(mid)["text"] == "Durable answer."
    assert terminal_events(store, mid) == ["completed"]
    assert provider.calls == 0
    assert engine.shutdown()
