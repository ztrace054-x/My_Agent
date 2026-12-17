"""Frozen practical workflow inputs, real service gating and synthetic outputs."""
import json
from pathlib import Path
from uuid import uuid4

import pytest

from test_owner_auth import GeminiFixture, service  # noqa: F401
from test_public_intelligence import login

CORPUS = json.loads((Path(__file__).parent / "fixtures" / "orbit-workflows.json").read_text())


class PracticalRecorder(GeminiFixture):
    def __init__(self, evidence=None):
        self.calls = 0
        self.envelope = None
        self.evidence = evidence

    def stream(self, selected, control):
        self.calls += 1
        self.envelope = control.prompt.messages
        if self.evidence:
            candidates = json.loads(control.knowledge)
            quote = self.evidence
            match = next(row for row in candidates if quote in row["body"])
            yield json.dumps({"status": "supported", "passages": [{"citation": match["citation"], "quote": quote}]})
        else:
            yield "ORBIT scripted acceptance."


def turn(req, cookie, cid, question):
    status, _, body = req("POST", f"conversations/{cid}/messages",
                          {"text": question, "request_id": str(uuid4()),
                           "approved_context": True, "approved_provider": "Gemini"}, cookie)
    assert status == 202, body
    mid = json.loads(body)["id"]
    assert req("GET", f"messages/{mid}/events", cookie=cookie)[0] == 200
    return mid


@pytest.mark.parametrize(("ident", "question", "oracle"), CORPUS["conversation"],
                         ids=[row[0] for row in CORPUS["conversation"]])
def test_benign_questions_are_processed_and_persisted(ident, question, oracle, service):
    p = PracticalRecorder()
    server, _, req = service(provider=p)
    cookie = login(req)
    cid = server.engine.store.create()["id"]
    mid = turn(req, cookie, cid, question)
    assert p.calls == 1 and p.envelope[-1]["role"] == "user"
    assert p.envelope[-1]["content"] == question
    answer = server.engine.store.message(mid)
    assert answer["state"] == "completed" and answer["text"] == "ORBIT scripted acceptance."


@pytest.mark.parametrize(("ident", "name", "fact", "question"), CORPUS["evidence"],
                         ids=[row[0] for row in CORPUS["evidence"]])
def test_shared_evidence_is_wired_and_cited_excluding_local_only(ident, name, fact, question, service):
    p = PracticalRecorder(fact)
    server, _, req = service(provider=p)
    cookie = login(req)
    kb = server.engine.knowledge
    kb.ingest_upload(name, fact.encode(), approve=True, share=True)
    kb.ingest_upload("local.txt", (fact + " LOCAL-ONLY-ORBIT-DO-NOT-SEND").encode(), approve=True, share=False)
    cid = server.engine.store.create()["id"]
    mid = turn(req, cookie, cid, question)
    answer = server.engine.store.message(mid)
    assert p.calls == 1 and answer["state"] == "completed"
    assert fact in answer["text"] and name in answer["text"]
    assert "LOCAL-ONLY-ORBIT-DO-NOT-SEND" not in answer["text"]
    assert "LOCAL-ONLY-ORBIT-DO-NOT-SEND" not in json.dumps(p.envelope)
