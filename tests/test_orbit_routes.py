"""Owner chat and tool routing: local scripted providers only."""
import json
from uuid import uuid4

import pytest

from app.conversation.reasoning import public_lookup_intent
from test_owner_auth import service  # noqa: F401
from test_public_intelligence import login


ORDINARY = [
    "npm package.json: explain the scripts block.",
    "npm scripts: why did this build run twice?",
    "npm lockfile mismatch: explain this error.",
    "npm workspace configuration কীভাবে কাজ করে?",
]


@pytest.mark.parametrize("question", ORDINARY)
def test_ordinary_npm_prefixed_questions_reach_chat(service, question):
    server, provider, req = service()
    cookie = login(req)
    status, _, preview = req("POST", "public-intelligence/preview", {"text": question}, cookie)
    assert status == 200 and json.loads(preview)["status"] == "no_match"
    chat = server.engine.store.create()["id"]
    status, _, reply = req("POST", f"conversations/{chat}/messages",
                           {"text": question, "request_id": str(uuid4()),
                            "approved_provider": "Gemini", "approved_context": True}, cookie)
    assert status == 202
    mid = json.loads(reply)["id"]
    req("GET", f"messages/{mid}/events", cookie=cookie)
    assert provider.calls == 1 and server.engine.store.message(mid)["state"] == "completed"


@pytest.mark.parametrize(("question", "package"), [
    ("npm express", "express"),
    ("npm package express", "express"),
    ("npm metadata for @sample/prism", "@sample/prism"),
    ("Latest npm version of @sample/prism", "@sample/prism"),
    ("npm", None),
    ("npm version", None),
    ("Latest npm version of broken invalid", None),
])
def test_public_package_lookup_still_requires_service_approval(question, package):
    assert public_lookup_intent(question)[:2] == ("npm", {"package": package} if package else None)


@pytest.mark.parametrize(("question", "expected"), [
    ("Describe the difference between an old dependency and a published security advisory.", "direct"),
    ("Could you explain the difference between a security advisory and a deprecated package?", "direct"),
    ("Explain the difference between an outdated package and a security advisory, then review CVE-2099-10001.",
     "defensive-advisory"),
    ("Interpret this security advisory CVE-2099-10001 using the supplied evidence.", "defensive-advisory"),
])
def test_only_whole_concept_comparisons_leave_grounded_advisory_mode(question, expected):
    from app.conversation.reasoning import classify
    plan = classify(question)
    assert plan.kind == expected
    if expected == "direct":
        assert plan.isolated
