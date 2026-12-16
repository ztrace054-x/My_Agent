"""Fresh scripted-adapter regressions for the TITAN V replacement."""
import pytest

from app.conversation.reasoning import CLARIFY
from app.conversation.routing import prompt_size
from test_reasoning import service, turn  # noqa: F401 (pytest fixture)


@pytest.mark.parametrize(("earlier", "correction", "request_text"), (
    ("Initial shipping threshold: 500 cents.",
     "Actually, make it 575.", "Write code for the shipping estimate."),
    ("Packaging currently targets Python 3.10.",
     "Correction: use Python 3.12.", "Debug the release tooling code."),
    ("আগের ডেলিভারি সীমা ৫০০ সেন্ট।",
     "সংশোধন: নতুন সর্বনিম্ন ৫৭৫ সেন্ট।", "Write code for delivery boundary cases."),
))
def test_latest_short_owner_message_arrives_in_order(service, earlier, correction, request_text):
    engine, provider = service
    cid = engine.store.create()["id"]
    provider.reply = ("Older scripted acknowledgment.",)
    turn(engine, cid, earlier)
    provider.reply = ("Omitted detail " + "🌱" * 2100,)
    turn(engine, cid, correction)
    engine.prompt_bytes = 5200
    provider.prompts.clear()
    provider.reply = ("Scripted result only.",)
    assert turn(engine, cid, request_text) == "Scripted result only."
    prompt, = provider.prompts
    owners = [row["content"] for row in prompt.messages if row["role"] == "user"]
    print(f"correction_present={correction in owners}; bytes={prompt_size(prompt)}; calls=1")
    assert owners == [earlier, correction, request_text]
    assert prompt_size(prompt) <= engine.prompt_bytes
    assert "Omitted detail" not in str(prompt.messages)


@pytest.mark.parametrize(("earlier", "query"), (
    ("Do not change the 575 limit. @project:other", "Write code for packaging. @project:own"),
    ("Do not change the 575 limit.", "New topic: write code for book labels."),
))
def test_oversized_reply_cannot_reopen_scope_or_topic(service, earlier, query):
    engine, provider = service
    cid = engine.store.create()["id"]
    provider.reply = ("🌱" * 2100,)
    turn(engine, cid, earlier)
    engine.prompt_bytes = 5200
    provider.reply = ("Scripted result only.",)
    turn(engine, cid, query)
    assert "575 limit" not in str(provider.prompts[-1].messages)


def test_reference_only_clarifies_without_assistant_answer(service):
    engine, provider = service
    cid = engine.store.create()["id"]
    provider.reply = ("🌱" * 2100,)
    turn(engine, cid, "The new example should use 575.")
    engine.prompt_bytes = 5200
    provider.prompts.clear()
    assert turn(engine, cid, "Debug this.") == CLARIFY
    assert not provider.prompts


def test_fallback_reuses_history_redaction(service):
    engine, provider = service
    cid = engine.store.create()["id"]
    provider.reply = ("🌱" * 2100,)
    turn(engine, cid, "Use 575. password=synthetic-fixture-marker")
    engine.prompt_bytes = 5200
    provider.reply = ("Scripted result only.",)
    turn(engine, cid, "Write code for the delivery estimate.")
    messages = str(provider.prompts[-1].messages)
    assert "Use 575." in messages
    assert "synthetic-fixture-marker" not in messages
