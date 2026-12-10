"""Deterministic local fault scenarios for turn recovery and replay."""
import argparse
import json
import logging
import os
import platform
import sqlite3
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter_ns
from unittest.mock import patch
from uuid import uuid4

from app.conversation.engine import Engine
from app.conversation.evidence import INSUFFICIENT
from app.conversation.providers import ProviderFailure, ProviderRouter
from app.conversation.reasoning import APPROVAL_REQUIRED
from app.conversation.store import Problem, Store
from scripts.context_performance import distribution

QUERY = "What is a prism?"
TERMINAL = {"completed", "interrupted", "cancelled", "failed"}


class FixtureProvider:
    name, model = "Recovery fixture", "offline"
    demo = configured = True
    timeout = 5

    def __init__(self):
        self.calls = 0
        self.started = Event()
        self.behavior = "normal"

    def stream(self, history, control):
        self.calls += 1
        self.started.set()
        if self.behavior == "cancel":
            if not control.event.wait(2):
                raise AssertionError("Cancellation was not signaled")
            control.check()
        if self.behavior == "timeout":
            control.stop("provider_timeout")
            control.check()
        if self.behavior == "incomplete":
            yield "Partial ordinary response."
            raise ProviderFailure("incomplete_stream")
        if self.behavior == "oversize":
            yield "x" * 65000
            return
        if self.behavior == "unsupported":
            yield '{"status":"supported","passages":[{"citation":"K1","quote":"Invented result."}]}'
            return
        yield "Offline fixture answer."


def wait_for_worker(engine, mid):
    with engine.lock:
        entry = engine.active.get(mid)
    if entry:
        entry[1].join(3)
        if entry[1].is_alive():
            raise RuntimeError("Fixture worker failed to stop")


def state(store, mid):
    row = store.message(mid)
    return row["state"], row["error"], row["text"]


def terminal_events(store, mid):
    with store.tx(False) as db:
        return [row[0] for row in db.execute(
            "SELECT event FROM events WHERE message=? ORDER BY seq", (mid,)) if row[0] in TERMINAL]


def submit(engine, query=QUERY, request=None):
    cid, request = engine.store.create()["id"], request or str(uuid4())
    mid = engine.submit(cid, request, query)
    return cid, request, mid


def recovery_fault(engine, provider, fault):
    store = engine.store
    actual_finish = store.finish
    calls = 0
    fail_once = True

    def finish(mid, terminal, code=None, *, text=""):
        nonlocal calls, fail_once
        calls += 1
        if fail_once:
            fail_once = False
            if fault in {"after_commit", "deleted_after_commit"}:
                actual_finish(mid, terminal, code, text=text)
            raise sqlite3.OperationalError("synthetic commit uncertainty")
        return actual_finish(mid, terminal, code, text=text)

    with patch.object(store, "finish", finish):
        cid, request, mid = submit(engine)
        wait_for_worker(engine, mid)
        pending_gate = engine.readiness(inference=False) == "storage_recovery"
        replay_safe = engine.submit(cid, request, QUERY) == mid and provider.calls == 1
        if fault == "deleted_after_commit":
            store.delete(cid)
        if fault == "competing_terminal":
            # Simulate a restart transaction persisting the final state before recovery.
            Store(store.path)
        engine.recover()
        ready = engine.readiness(inference=False) is None
    if fault == "deleted_after_commit":
        try:
            store.message(mid)
        except Problem as exc:
            consistent = exc.code == "unknown_message"
        else:
            consistent = False
    elif fault == "competing_terminal":
        consistent = state(store, mid)[:2] == ("interrupted", "server_restart")
        consistent &= terminal_events(store, mid) == ["interrupted"]
    else:
        consistent = state(store, mid) == ("completed", None, "Offline fixture answer.")
        consistent &= terminal_events(store, mid) == ["completed"]
    return dict(ok=pending_gate and replay_safe and ready and consistent,
                consistent=consistent, duplicate_prevented=replay_safe, finish_attempts=calls)


def queued_fault(engine, _):
    store = engine.store
    first, _ = store.reserve(store.create()["id"], "head", QUERY, "Fixture", "offline")
    second, _ = store.reserve(store.create()["id"], "tail", QUERY, "Fixture", "offline")
    actual_finish = store.finish
    fail_first, fail_second, calls = True, True, 0

    def finish(mid, terminal, code=None, *, text=""):
        nonlocal calls
        calls += 1
        if (mid == first and fail_first) or (mid == second and fail_second):
            raise sqlite3.OperationalError("synthetic row fault")
        return actual_finish(mid, terminal, code, text=text)

    with patch.object(store, "finish", finish):
        engine.persist(first, "failed", "storage_error", None, "")
        engine.persist(second, "completed", None, None, "Second result.")
        fail_second = False
        engine.recover()
        engine.recover()
        progressed = state(store, second) == ("completed", None, "Second result.")
        stayed_degraded = engine.readiness(inference=False) == "storage_recovery"
        first_not_overwritten = state(store, first)[0] == "streaming"
        fail_first = False
        engine.recover()
        engine.recover()
    consistent = (terminal_events(store, first) == ["failed"]
                  and terminal_events(store, second) == ["completed"])
    ok = progressed and stayed_degraded and first_not_overwritten and consistent and not engine.pending
    return dict(ok=ok, consistent=consistent, duplicate_prevented=True,
                tail_progress=progressed, finish_attempts=calls)


def interrupted_restart(engine, provider):
    store = engine.store
    cid = store.create()["id"]
    mid, _ = store.reserve(cid, "restart", QUERY, "Fixture", "offline")
    store.append(mid, "This is unfinished output.")
    # Reopen a disposable database only. No worker is active on this fixture.
    Store(store.path)
    replay = engine.submit(cid, "restart", QUERY)
    consistent = terminal_events(store, mid) == ["interrupted"] and state(store, mid)[:2] == (
        "interrupted", "server_restart")
    duplicate_free = replay == mid and provider.calls == 0
    return dict(ok=consistent and duplicate_free, consistent=consistent, duplicate_prevented=duplicate_free)


def terminal_case(engine, provider, behavior, expected, *, query=QUERY, response=None, diagnostic=None):
    provider.behavior = behavior
    cid, request, mid = submit(engine, query)
    if behavior == "cancel":
        if not provider.started.wait(2):
            raise RuntimeError("Fixture stream did not enter")
        engine.cancel(mid)
    wait_for_worker(engine, mid)
    row = state(engine.store, mid)
    consistent = row[:2] == expected and terminal_events(engine.store, mid) == [expected[0]]
    if response is not None:
        consistent &= row[2] == response
    if diagnostic is not None:
        consistent &= row[2].startswith(diagnostic) and "No automatic retry" in row[2]
    initial_calls = provider.calls
    same_turn = engine.submit(cid, request, query) == mid
    try:
        engine.submit(cid, request, query + " changed")
    except Problem as exc:
        conflict = (exc.status, exc.code) == (409, "idempotency_conflict")
    else:
        conflict = False
    duplicate_free = same_turn and conflict and provider.calls == initial_calls
    return dict(ok=consistent and duplicate_free, consistent=consistent, duplicate_prevented=duplicate_free)


def incomplete_evidence(engine, provider):
    engine.knowledge.ingest_upload("cedar.md", b"The Cedar ferry closes at dawn.", approve=True, share=True)
    return terminal_case(engine, provider, "unsupported", ("completed", None),
                         query="/kb Cedar ferry closes", response=INSUFFICIENT)


CASES = {
    "commit_failure": lambda e, p: recovery_fault(e, p, "before_commit"),
    "lost_commit_ack": lambda e, p: recovery_fault(e, p, "after_commit"),
    "deleted_after_lost_ack": lambda e, p: recovery_fault(e, p, "deleted_after_commit"),
    "durable_conflicting_terminal": lambda e, p: recovery_fault(e, p, "competing_terminal"),
    "blocked_queue_head": queued_fault,
    "restart_replay": interrupted_restart,
    "cancellation": lambda e, p: terminal_case(e, p, "cancel", ("cancelled", "cancelled"), response=""),
    "timeout_signal": lambda e, p: terminal_case(e, p, "timeout", ("failed", "provider_timeout"),
                                                diagnostic="The request timed out."),
    "partial_stream": lambda e, p: terminal_case(e, p, "incomplete", ("interrupted", "incomplete_stream")),
    "output_budget": lambda e, p: terminal_case(e, p, "oversize", ("failed", "output_limit"), response=""),
    "incomplete_evidence": incomplete_evidence,
    "unapproved_command": lambda e, p: terminal_case(
        e, p, "normal", ("completed", None), response=APPROVAL_REQUIRED,
        query="/skill 00000000-0000-4000-8000-000000000023"),
}


def benchmark(samples):
    results, totals = {}, Counter()
    with TemporaryDirectory(prefix="sora-recovery-eval-") as path, patch.dict(os.environ, {}, clear=True):
        for name, run in CASES.items():
            counts, times = Counter(), []
            for i in range(samples + 2):
                store = Store(Path(path) / f"{name}-{i}.sqlite3")
                provider = FixtureProvider()
                engine = Engine(store, ProviderRouter(provider))
                try:
                    start = perf_counter_ns()
                    metrics = run(engine, provider)
                    elapsed = (perf_counter_ns() - start) / 1e6
                finally:
                    if not engine.shutdown():
                        raise RuntimeError("Could not stop synthetic workers")
                if i >= 2:
                    times.append(elapsed)
                    counts.update(metrics)
                    counts["fixture_model_calls"] += provider.calls
            results[name] = dict(checks=dict(counts), latency_ms=distribution(times))
            totals.update(counts)
    return dict(mode="offline", suite_version=1, python=platform.python_version(),
                sqlite=sqlite3.sqlite_version, samples_per_case=samples, warmups_per_case=2,
                scenarios=len(results), total=len(results) * samples, totals=dict(totals),
                live_model_calls=0, external_action_calls=0, cases=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20, choices=range(1, 51), metavar="1..50")
    args = parser.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    print(json.dumps(benchmark(args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
