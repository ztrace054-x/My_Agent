"""Conversation-contract checks using only synthetic questions and providers."""
import json
from uuid import uuid4

import pytest

from app.conversation.instructions import wire_messages
from app.conversation.providers import ProviderFailure
from test_reasoning import service, turn  # noqa: F401


@pytest.mark.parametrize(("query", "required"), [
    ("Can you deploy the site and send an email for me?", (
        "no remote execution", "deployment or messaging tools", "approval cannot add a capability",
    )),
    ("Can you analyze a PCAP directly?", ("no packet capture or PCAP parser",)),
    ("Explain the difference between IDOR and BOLA.", ("object-level", "server-side")),
    ("BOPLA আর UUIDv4 কী?", ("property-level", "122 random bits")),
    ("Does RAG require a vector database?", ("SQLite FTS5", "does not guarantee accuracy")),
    ("Debug this traceback.", ("Private checklist", "Do not display")),
])
def test_focused_prompt_contract(service, query, required):  # noqa: F811
    engine, provider = service
    assert turn(engine, engine.store.create()["id"], query) == "Synthetic answer"
    prompt, = provider.prompts
    core = prompt.messages[0]["content"]
    assert "Request workflow (sora.turn.v1)" not in core
    assert all(term.lower() in core.lower() for term in required)
    assert prompt.messages[-1]["content"] == query


def test_technical_guidance_is_not_always_on_or_inserted_in_grounded_contract():
    plain = wire_messages([{"role": "user", "text": "A cotton rag is a cleaning cloth."}])[0]["content"]
    assert "SQLite FTS5" not in plain and "122 random bits" not in plain
    history = [{"role": "user", "text": "/kb What does this note say about IDOR and RAG?"}]
    grounded = wire_messages(history, knowledge=json.dumps([{"text": "Fixture evidence."}]))[0]["content"]
    assert "exact verbatim quote" in grounded
    assert "SQLite FTS5" not in grounded and "122 random bits" not in grounded


@pytest.mark.parametrize(("code", "message"), [
    ("provider_timeout", "does not establish a quota issue"),
    ("provider_quota", "rate or quota limit"),
    ("groq_quota_stop", "local Groq stop marker"),
    ("provider_quota_budget", "recent quota estimate"),
    ("provider_http_error", "provider returned an HTTP error"),
    ("provider_error", "failed without a confirmed cause"),
])
def test_failed_turn_explains_only_the_known_failure_without_retry(
        service, monkeypatch, code, message):  # noqa: F811
    engine, provider = service
    sends = []

    def failed(selected, control):
        sends.append(control)
        yield "Partial fixture output."
        raise ProviderFailure(code)

    monkeypatch.setattr(provider, "stream", failed)
    cid = engine.store.create()["id"]
    request = str(uuid4())
    mid = engine.submit(cid, request, "Explain the fixture.")
    with engine.lock:
        active = engine.active.get(mid)
    if active:
        active[1].join(7)
    row = engine.store.message(mid)
    assert row["state"] == "failed" and row["error"] == code
    expected = "Partial fixture output.\n\n"
    assert row["text"].startswith(expected) and message in row["text"][len(expected):]
    assert "No automatic retry" in row["text"]
    assert engine.submit(cid, request, "Explain the fixture.") == mid
    assert len(sends) == 1
