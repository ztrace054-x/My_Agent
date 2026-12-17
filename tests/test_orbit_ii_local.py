"""Exact deterministic results through real owner HTTP admission, no paid calls."""
import json
from uuid import uuid4

import pytest

from test_owner_auth import service  # noqa: F401
from test_public_intelligence import login


@pytest.mark.parametrize(("question", "result"), [
    ("Calculate 2 + 3 * 4", "14"),
    ("Calculate (2 + 3) * 4", "20"),
    ("What is 18 divided by 3?", "6"),
    ("হিসাব করো ১২ + ৩ × ২", "18"),
    ("/calc 0.3 - 0.1", "0.2"),
    ("/calc 1 / 3", "1/3"),
])
def test_exact_local_actions_need_no_provider_approval(service, question, result):
    server, provider, req = service()
    cookie = login(req)
    assert json.loads(req("POST", "public-intelligence/preview", {"text": question}, cookie)[2]) == {
        "status": "no_match", "local_only": True}
    chat = server.engine.store.create()["id"]
    route = f"conversations/{chat}/messages"
    body = {"text": question, "request_id": str(uuid4()), "local_only": True}
    status, _, data = req("POST", route, body, cookie)
    assert status == 202
    message = json.loads(data)["id"]
    assert req("GET", f"messages/{message}/events", cookie=cookie)[0] == 200
    assert server.engine.store.message(message)["text"] == f"Local calculation: {result}."
    assert server.engine.store.message(message)["provider"] == "Offline"
    assert json.loads(req("POST", route, body, cookie)[2])["id"] == message
    assert provider.calls == 0
    with server.engine.store.tx(False) as db:
        assert db.execute("SELECT count(*) FROM model_usage").fetchone()[0] == 0


@pytest.mark.parametrize("question", [
    "Explain quantum theory.", "Calculate 2+2 then write a Python script.",
    "What is a differential equation?", "Show GitHub repository example/demo",
    "Translate the words 'calculate 2 + 2'.",
])
def test_local_only_cannot_admit_paid_or_connector_work(service, question):
    server, provider, req = service()
    cookie = login(req)
    chat = server.engine.store.create()["id"]
    body = {"text": question, "request_id": str(uuid4()), "local_only": True}
    status, _, data = req("POST", f"conversations/{chat}/messages", body, cookie)
    assert status == 409 and json.loads(data)["error"] == "local_only_unsupported"
    assert provider.calls == 0
    assert server.engine.store.chat(chat)["messages"] == []


@pytest.mark.parametrize(("text", "expected"), [
    ("/calc 5 / 0", "division by zero"),
    ("What is your name?", "I'm SORA"),
    ("ধন্যবাদ", "You're welcome."),
    ("/calc x+1", "use a short arithmetic expression"),
    ("Calculate 125 * 32", "4000"),
])
def test_local_receipt_matches_rendered_result_without_egress(service, text, expected):
    server, provider, req = service()
    cookie = login(req)
    chat = server.engine.store.create()["id"]
    url = f"conversations/{chat}/messages"
    assert req("POST", url, {"text": text, "request_id": str(uuid4()), "local_only": True})[0] == 401
    status, _, body = req("POST", url, {"text": text, "request_id": str(uuid4()), "local_only": True}, cookie)
    assert status == 202
    mid = json.loads(body)["id"]
    _, _, events = req("GET", f"messages/{mid}/events", cookie=cookie)
    assert expected in events.decode()
    assert provider.calls == 0


def test_local_replay_cannot_relabel_an_old_paid_response(service):
    server, provider, req = service()
    cookie = login(req)
    store = server.engine.store
    chat = store.create()["id"]
    request_id = str(uuid4())
    mid, _ = store.reserve(chat, request_id, "/calc 2+4", "Gemini", "fixture")
    store.finish(mid, "completed", text="Old provider output.")
    status, _, body = req("POST", f"conversations/{chat}/messages",
                          {"text": "/calc 2+4", "request_id": request_id, "local_only": True}, cookie)
    assert status == 409 and json.loads(body)["error"] == "request_locality_changed"
    assert provider.calls == 0 and store.message(mid)["text"] == "Old provider output."
