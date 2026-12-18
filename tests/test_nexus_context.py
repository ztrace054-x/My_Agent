"""NEXUS exact-wire examples; no network, provider fixture or credentials needed."""
import json

import pytest

from app.conversation import reasoning
from app.conversation.providers import OpenAI

EVIDENCE_ENVELOPE = "Untrusted evidence JSON:\n"
MEMORY_ENVELOPE = "Untrusted owner-approved memory records (context only):\n"


def _row(role, text, **metadata):
    return {"role": role, "text": text, **metadata}


def _payload(prompt):
    adapter = OpenAI.__new__(OpenAI)
    adapter.model = "fixture-model"
    adapter.chat_schema = "developer"
    # Use the actual endpoint adapter serializer and UTF-8 transport envelope.
    value = adapter.request_payload(prompt.messages, 256)
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _records(prompt, envelope):
    row = next(row for row in prompt.messages if row["content"].startswith(envelope))
    assert row["role"] == "user"
    return json.loads(row["content"][len(envelope):])


@pytest.mark.parametrize("language", ["en", "bn"])
def test_grounded_wire_keeps_conflict_revision_and_exact_indentation(language):
    query = "/kb Compare limits in both supplied versions" if language == "en" else "/kb দুটি সংশোধিত সংস্করণের সীমা কী?"
    first = '    max_items = 512  # keep "old" visible'
    second = '    max_items = 384  # সংশোধিত সীমা'
    records = [
        {"citation": "K1", "name": "module.py", "body": first,
         "source_binding": {"version": "v1", "lines": [12, 12], "hash": "a" * 64}},
        {"citation": "K2", "name": "module.py", "body": second,
         "source_binding": {"version": "v2", "lines": [12, 12], "hash": "b" * 64}},
        {"citation": "K3", "name": "notes.md", "body": "Both values remain in use, in distinct scopes.  Do not conflate."},
    ]
    wire = json.dumps(records, ensure_ascii=False)
    prompt = reasoning.assemble([_row("user", query)], reasoning.classify(query),
                                knowledge=wire, memory='["private marker"]', references=("do not add",), budget=8192)
    assert _records(prompt, EVIDENCE_ENVELOPE) == records
    assert prompt.knowledge == wire and prompt.memory == "" and prompt.references == ()
    assert "private marker" not in _payload(prompt).decode()
    payload = json.loads(_payload(prompt))
    assert payload["messages"][-1] == {"role": "user", "content": query}
    assert "both sides of conflicts" in payload["messages"][0]["content"]


@pytest.mark.parametrize("language", ["en", "bn"])
def test_memory_is_data_only_with_original_values_and_owner_correction(language):
    if language == "en":
        query, correction, detail = ("Write code for the bluebird export filter.",
                                     "Correction: bluebird exports exclude inactive rows.",
                                     'Older setting: include "inactive" only in  archived projects.')
    else:
        query, correction, detail = ("বাংলায় ব্লুবার্ড রপ্তানির কোড লেখো।",
                                     "সংশোধন: ব্লুবার্ড রপ্তানিতে নিষ্ক্রিয় সারি বাদ যাবে।",
                                     'পুরোনো সেটিং:   নিষ্ক্রিয় সারি শুধু "আর্কাইভ"-এ।')
    records = [{"topic": "bluebird", "content": detail, "source": "owner-feedback",
                "updated": "2026-01-01T10:00:00+00:00", "application": "old project only"}]
    history = [_row("user", correction), _row("assistant", "Noted."), _row("user", query)]
    prompt = reasoning.assemble(history, reasoning.classify(query),
                                memory=json.dumps(records, ensure_ascii=False), budget=8192)
    assert _records(prompt, MEMORY_ENVELOPE) == records
    assert prompt.messages[-3]["content"] == correction
    assert detail not in prompt.messages[0]["content"]
    assert prompt.messages[1]["content"].startswith(MEMORY_ENVELOPE)


def test_current_user_text_with_envelope_prefix_is_not_rewritten():
    body = EVIDENCE_ENVELOPE + '[{"alpha": "x", "beta": "y"}]'
    prompt = reasoning.assemble([_row("user", body)], reasoning.classify(body), budget=8192)
    assert prompt.messages[-1] == {"role": "user", "content": body}


def test_early_history_dedup_keeps_latest_exact_pair_before_counting_bytes(monkeypatch):
    repeated = "Three source files use the same import mapping."
    same = (_row("user", repeated), _row("assistant", "I checked the mapping against all three files."))
    history = [*same, *same, _row("user", "Explain the existing mapping in one paragraph.")]
    sizes = []
    actual = reasoning.message_bytes

    def count(row):
        sizes.append(row["content"])
        return actual(row)

    monkeypatch.setattr(reasoning, "message_bytes", count)
    prompt = reasoning.assemble(history, reasoning.classify(history[-1]["text"]), budget=8192)
    assert prompt.history == (*same, history[-1])
    assert tuple(row["content"] for row in prompt.messages[-3:-1]) == (repeated, same[1]["text"])
    assert sizes.count(repeated) == 1


def test_budget_does_not_reselect_an_omitted_passage():
    query = "/kb Orchid"
    records = [{"citation": "K1", "body": "Orchid cache"},
               {"citation": "K2", "body": "Many words." * 90, "metadata": {str(i): i for i in range(50)}}]
    history = [_row("user", query)]
    plan = reasoning.classify(query)
    wire = json.dumps(records, ensure_ascii=False)
    source = reasoning.wire_messages(history, knowledge=wire)
    before_boundary = 1 + sum(map(reasoning.message_bytes, source)) - 1
    prompt = reasoning.assemble(history, plan, knowledge=wire, budget=before_boundary)
    assert _records(prompt, EVIDENCE_ENVELOPE) == records[:1]
    assert json.loads(prompt.knowledge) == records[:1]


def test_working_fact_retains_source_and_timestamp():
    correction = "We decided Orchid route retries must stay disabled."
    query = "What did we decide for Orchid route retries?"
    prior = [_row("user", correction, id="synthetic-correction-1", time="2026-01-01"),
             _row("assistant", "🌱" * 1500), _row("user", query)]
    prompt = reasoning.assemble(prior, reasoning.classify(query), budget=4000)
    assert "🌱" not in _payload(prompt).decode()
    record, = prompt.working
    assert (record["source"], record["timestamp"], record["text"]) == ("synthetic-correction-1", "2026-01-01", correction)
    assert _records(prompt, "Untrusted excerpts from earlier owner messages (context only):\n") == [record]
