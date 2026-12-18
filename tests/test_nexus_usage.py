"""Additive, sanitized provider-attempt accounting against disposable SQLite."""

import pytest

from app.conversation.store import Store
from app.conversation.usage import Attempt


def create_turn(store):
    return store.reserve(store.create()["id"], "synthetic-request", "Fixture", "OpenAI", "fixture-model")[0]


def row(store, attempt):
    with store.tx(False) as db:
        return dict(db.execute("SELECT * FROM model_usage WHERE id=?", (attempt.id,)).fetchone())


def test_provider_wire_metadata_visible_during_attempt_and_preserved_at_finish(tmp_path):
    store = Store(tmp_path / "test.db")
    mid = create_turn(store)
    attempt = Attempt(endpoint="/responses", request_bytes=412, category="fixture")
    store.begin_attempt(mid, attempt, 0)
    assert (row(store, attempt)["endpoint"], row(store, attempt)["request_bytes"]) == ("/responses", 412)
    assert row(store, attempt)["finished"] is None
    attempt.observe({"usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60,
                               "prompt_tokens_details": {"cached_tokens": 10, "cache_write_tokens": 5},
                               "completion_tokens_details": {"reasoning_tokens": 8}}})
    attempt.finished = "fixture-complete"
    attempt.success = True
    store.record_usage(mid, [attempt], 85)
    saved = row(store, attempt)
    assert (saved["success"], saved["finished"], saved["task_category"]) == (1, "fixture-complete", "fixture")
    assert (saved["endpoint"], saved["request_bytes"]) == ("/responses", 412)
    assert [saved[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens",
                               "cached_input_tokens", "cache_creation_input_tokens", "thinking_tokens")] == [
        40, 20, 60, 10, 5, 8
    ]


@pytest.mark.parametrize("endpoint", ["/chat/completions", "/responses", "/messages"])
def test_late_and_direct_receipts_record_known_endpoint(tmp_path, endpoint):
    store = Store(tmp_path / "test.db")
    mid = create_turn(store)
    first = Attempt()
    store.begin_attempt(mid, first, 0)
    assert row(store, first)["request_bytes"] is None
    first.endpoint, first.request_bytes = endpoint, 65
    last = Attempt(endpoint=endpoint, request_bytes=81, category="fixture category")
    store.record_usage(mid, [first, last], 5)
    assert (row(store, first)["endpoint"], row(store, first)["request_bytes"]) == (endpoint, 65)
    assert (row(store, last)["endpoint"], row(store, last)["request_bytes"]) == (endpoint, 81)
    assert row(store, last)["task_category"] == "fixture category"


@pytest.mark.parametrize(("endpoint", "count"), [
    ("https://fixture.invalid/private-path", 0), ("/messages?private=sensitive", True),
    ("/v1/user-text", -1), (["/responses"], "42"), (None, 2**63),
])
def test_invalid_wire_metadata_is_null(tmp_path, endpoint, count):
    store = Store(tmp_path / "test.db")
    mid = create_turn(store)
    attempt = Attempt(endpoint=endpoint, request_bytes=count)
    store.begin_attempt(mid, attempt, 0)
    store.record_usage(mid, [attempt], 1)
    saved = row(store, attempt)
    assert saved["endpoint"] is None
    assert saved["request_bytes"] is None
    assert saved["total_tokens"] is None


def test_historical_row_migrates_without_inferred_telemetry(tmp_path):
    path = tmp_path / "historical.db"
    store = Store(path)
    mid = create_turn(store)
    attempt = Attempt(tokens={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    store.record_usage(mid, [attempt], 3)
    with store.tx() as db:
        db.execute("ALTER TABLE model_usage DROP COLUMN endpoint")
        db.execute("ALTER TABLE model_usage DROP COLUMN request_bytes")
    migrated = Store(path)
    saved = row(migrated, attempt)
    assert saved["total_tokens"] == 15
    assert saved["endpoint"] is None
    assert saved["request_bytes"] is None
    assert row(Store(path), attempt) == saved


@pytest.mark.parametrize("usage", [
    {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 16},
    {"prompt_tokens": 10, "total_tokens": 9},
    {"prompt_tokens": 10, "cached_input_tokens": 6, "cache_creation_input_tokens": 5},
    {"completion_tokens": 5, "completion_tokens_details": {"reasoning_tokens": 6}},
    {"prompt_tokens": True},
    {"prompt_tokens": -1},
    {"prompt_tokens": 2**63},
    {"cached_input_tokens": 2, "prompt_tokens_details": {"cached_tokens": 8}},
])
def test_contradictory_or_malformed_receipt_is_unknown(usage):
    attempt = Attempt()
    attempt.observe({"usage": usage})
    assert attempt.reported_tokens() == {}


def test_malformed_trailer_invalidates_previous_partial_counts():
    attempt = Attempt()
    attempt.observe({"usage": {"prompt_tokens": 10}})
    attempt.observe({"usage": {"total_tokens": "15"}})
    attempt.observe({"usage": {"total_tokens": 15}})
    assert attempt.reported_tokens() == {}


def test_valid_receipt_after_ignored_malformed_first_frame():
    attempt = Attempt()
    attempt.observe({"usage": {"prompt_tokens": True}})
    attempt.observe({"usage": {"prompt_tokens": 0, "completion_tokens": 3, "total_tokens": 3}})
    assert attempt.reported_tokens() == {"prompt_tokens": 0, "completion_tokens": 3, "total_tokens": 3}


def test_cumulative_usage_is_not_added_and_null_trailer_is_ignored():
    attempt = Attempt()
    opening = {"prompt_tokens": 16, "cached_input_tokens": 5}
    completion = dict(opening, completion_tokens=7, total_tokens=23)
    for usage in opening, None, {}, completion, completion:
        attempt.observe({"usage": usage})
    assert attempt.tokens == completion
    assert attempt.reported_tokens() == completion


def test_missing_details_do_not_destroy_valid_counts_or_zero_fill():
    attempt = Attempt()
    attempt.observe({"usage": {"prompt_tokens": 10, "completion_tokens": 5,
                               "prompt_tokens_details": {"cached_tokens": None},
                               "completion_tokens_details": {"reasoning_tokens": 0}}})
    assert attempt.reported_tokens() == {"prompt_tokens": 10, "completion_tokens": 5, "thinking_tokens": 0}
