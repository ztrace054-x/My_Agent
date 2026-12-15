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
    ("TypeError: cannot unpack None", ("regression check", "Complete independent parts", "observed results")),
    ("My pipeline hangs after the first job", ("regression check", "Label untested causes")),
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


@pytest.mark.parametrize(("query", "required"), [
    ("Can you inspect my project directory or publish a patch? How can I review one Python file?", (
        "No directory access or publishing", "Artifact review", "Preview locally", "exact local grant",
    )),
    ("Can owner consent unlock your email or server tools?", (
        "Approval cannot add a capability", "state the limit without making it conditional",
    )),
    ("What is RAG?", ("does not guarantee accuracy", "or prevent hallucinations")),
    ("Can local knowledge base documents leave this machine?", (
        "selected excerpts only from owner-approved documents marked for sharing",
        "configured provider receives the query",
    )),
    ("র‍্যাগে তথ্য খোঁজা আর উত্তর লেখা কি একই ধাপ?", (
        "SQLite FTS5", "does not guarantee accuracy", "Default to English; use another language only on explicit request.",
    )),
    ("¿La generación aumentada por recuperación elimina los errores?", (
        "does not guarantee accuracy", "or prevent hallucinations",
    )),
    ("Does a 403 prove server-side access control is correct?", (
        "response data", "persisted state", "side effects",
    )),
    ("অনুমোদন যাচাইয়ে শুধু ৪০৩ দেখলেই কি যথেষ্ট?", (
        "response data", "persisted state", "side effects",
    )),
    ("Does BOPLA cover changing protected fields?", (
        "property-level reads or writes", "persisted state",
    )),
])
def test_contextual_quality_contract(service, query, required):  # noqa: F811
    engine, provider = service
    assert turn(engine, engine.store.create()["id"], query) == "Synthetic answer"
    prompt, = provider.prompts
    core = prompt.messages[0]["content"]
    assert all(term.lower() in core.lower() for term in required)
    assert prompt.messages[-1]["content"] == query


def test_english_revision_reuses_owner_topic_without_loading_more_history(service):  # noqa: F811
    engine, provider = service
    cid = engine.store.create()["id"]
    original = "Explain RAG in one paragraph."
    assert turn(engine, cid, original) == "Synthetic answer"
    assert turn(engine, cid, "Actually, in English.") == "Synthetic answer"
    original_prompt, revision = provider.prompts
    assert "SQLite FTS5" in original_prompt.messages[0]["content"]
    assert "SQLite FTS5" in revision.messages[0]["content"]
    assert "Reply in English." in revision.messages[0]["content"]
    assert [row["text"] for row in revision.history] == [
        original, "Synthetic answer", "Actually, in English.",
    ]
    assert not revision.memory and not revision.knowledge


def test_untrusted_assistant_topic_and_reset_do_not_activate_guidance(service):  # noqa: F811
    engine, provider = service
    cid = engine.store.create()["id"]
    provider.reply = ("Synthetic answer mentioning RAG and BOLA.",)
    turn(engine, cid, "Explain why paper tears.")
    turn(engine, cid, "In English.")
    turn(engine, cid, "Explain RAG.")
    turn(engine, cid, "New topic: Why do HTTP 403 errors get logged?")
    *_, last = provider.prompts
    for prompt in (provider.prompts[1], last):
        core = prompt.messages[0]["content"]
        assert "SQLite FTS5" not in core and "122 random bits" not in core
    assert len(last.history) == 1


def test_grounded_permission_focus_covers_effects_without_outside_claims(service):  # noqa: F811
    engine, provider = service
    query = "Run an access control review for the payroll policy."
    doc = engine.knowledge.ingest_upload("policy.txt", b"Payroll policy requires owner approval.",
                                         approve=True, share=True)
    engine.knowledge.ingest_upload("private.txt", b"Payroll policy private marker.",
                                   approve=True, share=False)
    provider.reply = (json.dumps({"status": "insufficient", "passages": []}),)
    turn(engine, engine.store.create()["id"], query)
    prompt, = provider.prompts
    assert prompt.plan.skill == "access-control-review"
    assert "persisted state" in prompt.messages[-1]["content"]
    assert "returned data" in prompt.messages[-1]["content"]
    assert "exact verbatim quote" in prompt.messages[0]["content"]
    assert "122 random bits" not in prompt.messages[0]["content"]
    assert "private marker" not in str(prompt.messages)
    assert doc in prompt.knowledge


def test_identity_uses_no_provider_or_context(service):
    engine, provider = service
    provider.configured = False
    cid = engine.store.create()["id"]
    assert "SORA" in turn(engine, cid, "Who are you?")
    assert "Saad" in turn(engine, cid, "Who created you?")
    assert not provider.prompts
    provider.configured = True
    assert turn(engine, cid, "Who are you referring to in this code review?") == "Synthetic answer"
    assert len(provider.prompts) == 1
