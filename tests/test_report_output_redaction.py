import io
import json
from types import SimpleNamespace

import pytest

from app.conversation.engine import Engine
from app.conversation.providers import Control, ProviderFailure
from app.conversation.server import Handler
from app.conversation.store import Store
from app.conversation.usage import monotonic


@pytest.mark.parametrize(
    "query,error,state",
    [
        ("Evidence report", None, "completed"),
        ("Evidence report", ValueError, "failed"),
        ("Evidence report", ProviderFailure, "interrupted"),
        ("Hello", None, "completed"),
        ("Scope review", None, "completed"),
        ("Evidence report and rules of engagement", None, "completed"),
    ],
)
def test_report_output_boundary(tmp_path, query, error, state):
    chunks = [
        "The service returned an ordinary response. Key sk-1234",
        "567890abcdef; Authorization: Bea",
        "rer synthetic-bearer; password=synthetic-",
        "password.",
    ]
    secrets = ("sk-1234567890abcdef", "synthetic-bearer", "synthetic-password")
    report = query == "Evidence report"
    store = Store(tmp_path / "test.sqlite3")
    cid = store.create()["id"]
    mid, _ = store.reserve(cid, "fixture-request", query, "mock", "fixture")

    def stream(history, control):
        for chunk in chunks:
            yield chunk
            if report:
                assert store.message(mid)["text"] == ""
        if error is ProviderFailure:
            raise error("incomplete_stream")
        if error:
            raise error(secrets[0])

    provider = SimpleNamespace(timeout=5, stream=stream)
    engine = Engine(store, SimpleNamespace(provider=provider, record=lambda _provider, _success: None))
    engine.run(cid, "fixture-request", mid, provider, Control(), monotonic())

    handler = Handler.__new__(Handler)
    handler.check = lambda: None
    handler.authorize = lambda: None  # Engine/SSE fixture; HTTP authorization is tested separately.
    handler.headers_for = lambda *args: None
    handler.server = SimpleNamespace(engine=engine)
    handler.command = "GET"
    handler.path = f"/api/v1/messages/{mid}/events"
    handler.wfile = io.BytesIO()
    handler.route()
    wire = handler.wfile.getvalue().decode()
    events = [json.loads(line[6:]) for line in wire.splitlines() if line.startswith("data: ")]
    assert events[-1]["state"] == state
    delivered = "".join(event["delta"] for event in events)
    stored = Store(tmp_path / "test.sqlite3").message(mid)
    assert stored["text"] == delivered

    if report:
        with store.tx(False) as db:
            persisted_events = [
                tuple(row) for row in db.execute("SELECT * FROM events WHERE message=?", (mid,))
            ]
        assert all(secret not in wire + repr(stored) + repr(persisted_events) for secret in secrets)
        assert delivered == (
            "The service returned an ordinary response. Key [REDACTED]; "
            "Authorization: [REDACTED]; password=[REDACTED]"
            if error is None else ""
        )
    else:
        assert delivered == "".join(chunks)
