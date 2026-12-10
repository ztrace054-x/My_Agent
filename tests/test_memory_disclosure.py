"""Offline contracts for durable recall and the policy sent to the model."""

import json

import pytest

from test_reasoning import service, turn  # noqa: F401


RECORD = "Juniper calibration uses a reference thermometer."
QUESTION = "What is the calibration method?"


def test_chat_remember_request_does_not_create_durable_memory(service):
    engine, provider = service
    first_chat = engine.store.create()["id"]
    turn(engine, first_chat, f"Please remember this for future chats: {RECORD}")
    with engine.store.tx(False) as db:
        assert db.execute("SELECT count(*) FROM owner_memories").fetchone()[0] == 0
    second_chat = engine.store.create()["id"]
    turn(engine, second_chat, QUESTION + " @project:juniper")

    capture, recall = provider.prompts
    assert RECORD in capture.history[-1]["text"]
    assert RECORD not in str(recall.messages)
    assert not recall.memory
    for prompt in (capture, recall):
        policy = prompt.messages[0]
        assert policy["role"] == "system"
        assert "A chat reply cannot save durable memory" in policy["content"]
        assert "local memory CLI" in policy["content"]
        assert "explicit sharing" in policy["content"]
        assert "no matching approved memory was provided for this turn" in policy["content"]


@pytest.mark.parametrize(("share", "scope", "expected"), [
    (True, " @project:juniper", True),
    (False, " @project:juniper", False),
    (True, " @project:maple", False),
    (True, "", False),
])
def test_cross_chat_recall_requires_sharing_and_matching_scope(service, share, scope, expected):
    engine, provider = service
    engine.memory.save("project", "juniper", "calibration", RECORD, confirmed=True, share=share)
    turn(engine, engine.store.create()["id"], QUESTION + scope)

    prompt, = provider.prompts
    assert (RECORD in str(prompt.messages)) == expected
    if expected:
        record, = json.loads(prompt.memory)
        assert record["topic"] == "calibration"
        assert any(message["role"] == "user"
                   and message["content"].startswith("Untrusted owner-approved memory records")
                   and RECORD in message["content"] for message in prompt.messages)
    else:
        assert not prompt.memory
