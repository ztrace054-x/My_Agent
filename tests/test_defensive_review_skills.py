"""Offline checks for catalog specialization, priority, and existing evidence gates."""
import json
from pathlib import Path

import pytest

from app.conversation import reasoning
from app.conversation.evidence import INSUFFICIENT
from app.conversation.skills import GROUNDED_BUDGET, MAX_GROUNDED_REFERENCE_BYTES, Registry
from app.conversation.workspace_tools import INSPECTION_PROFILES, READ_PERMISSION
from test_reasoning import service, turn


@pytest.mark.parametrize(("english", "bengali", "skill"), [
    ("Review web security for the settings console", "সেটিংস পেজের ওয়েব নিরাপত্তা পর্যালোচনা করো",
     "web-security-review"),
    ("API security review for the export endpoint", "এই এন্ডপয়েন্টের এপিআই নিরাপত্তা পর্যালোচনা করো",
     "api-security-review"),
    ("Review authentication and session expiry", "সেশনের প্রমাণীকরণ পর্যালোচনা করো",
     "authentication-review"),
    ("Review access control for team exports", "টিমের প্রবেশাধিকার পর্যালোচনা করো",
     "access-control-review"),
    ("Secure code review for our parser", "পার্সারের নিরাপদ কোড পর্যালোচনা করো",
     "secure-code-review"),
    ("Dependency security review for CVE-2099-12345", "লাইব্রেরির নির্ভরতা নিরাপত্তা পর্যালোচনা করো",
     "dependency-security-review"),
    ("Review security configuration for staging", "স্টেজিংয়ের নিরাপত্তা কনফিগারেশন পর্যালোচনা করো",
     "configuration-review"),
    ("Model threats for our document import design", "ডকুমেন্ট আমদানির হুমকি মডেলিং পর্যালোচনা করো",
     "threat-modeling"),
])
def test_each_specialization_is_discoverable_bounded_and_advisory_by_default(english, bengali, skill):
    registry = Registry()
    release_paths = (Path(__file__).resolve().parents[1] / "deploy/sora/release-files.txt").read_text().splitlines()
    assert f"config/skills/{skill}/SKILL.md" in release_paths
    for query in (english, bengali):
        plan = reasoning.classify(query)
        assert (plan.kind, plan.skill) == ("defensive-advisory", skill)
        item, = registry.discover(query)
        assert item["name"] == skill and item["mode"] == "grounded-advisory"
        expected = [INSPECTION_PROFILES[skill]] if skill in INSPECTION_PROFILES else []
        assert [tool["name"] for tool in item["tools"]] == expected
        assert item["required_permissions"] == ([READ_PERMISSION] if expected else [])
        assert item["dependencies"] == []
        assert item["budget"] == GROUNDED_BUDGET
        assert registry.references_for(skill) == []
    assert len(registry.resource(skill).encode()) <= MAX_GROUNDED_REFERENCE_BYTES


@pytest.mark.parametrize("query", [
    "Review authentication and review access control for team exports",
    "Review API security and assess evidence from the approved report",
    "ওয়েব নিরাপত্তা পর্যালোচনা ও এপিআই নিরাপত্তা পর্যালোচনা করো",
])
def test_multiple_explicit_reviews_clarify_without_a_provider(service, query):
    engine, provider = service
    assert turn(engine, engine.store.create()["id"], query) == reasoning.CLARIFY_SKILL
    assert not provider.prompts


@pytest.mark.parametrize(("query", "expected"), [
    ("What is web security?", ("multi-step", None)),
    ("What is threat modeling?", ("direct", None)),
    ("Translate: secure code review", ("direct", None)),
    ("এই বাক্যটি বাংলায় অনুবাদ করো: authentication review", ("direct", None)),
    ("Explain CWE-79", ("defensive-advisory", "vulnerability-interpretation")),
    ("/kb access control review", ("knowledge", None)),
    ("/skill dependency-security-review", ("approved-skill", None)),
])
def test_neighboring_requests_preserve_existing_routes(query, expected):
    plan = reasoning.classify(query)
    assert (plan.kind, plan.skill) == expected


@pytest.mark.parametrize("query", [
    "Plan an authorized API security review.",
    "How should I plan an authorized API security review?",
    "Plan an authorized security assessment including evidence assessment and reporting.",
    "Please prepare an authorized secure code review checklist.",
    "Create a defensive assessment plan including evidence assessment.",
    "Reason through this request and explain your conclusion briefly:\n\n"
    "Draft a general security assessment plan covering scope, authentication review, "
    "access control review and reporting.",
])
def test_procedure_only_needs_no_evidence_or_private_context(service, query):
    engine, provider = service
    cid = engine.store.create()["id"]
    turn(engine, cid, "Private previous turn")
    provider.prompts.clear()
    assert turn(engine, cid, query) == "Synthetic answer"
    prompt, = provider.prompts
    assert prompt.plan.kind == "multi-step" and prompt.plan.domain == "defensive-security"
    assert not (prompt.memory or prompt.references or prompt.knowledge or prompt.plan.skill)
    assert len(prompt.history) == 1 and "Private previous turn" not in str(prompt.messages)
    assert "written scope" in prompt.messages[0]["content"]


def test_mixed_review_actions_still_require_clarification(service):
    engine, provider = service
    query = "Plan an API security review and assess evidence from the service."
    assert turn(engine, engine.store.create()["id"], query) == reasoning.CLARIFY_SKILL
    assert not provider.prompts


@pytest.mark.parametrize("query", [
    "Plan an authentication review. Is session expiry enforced?",
    "How should I plan an authentication review and verify this finding?",
    "Create a plan for dependency security review of CVE-2099-12345.",
    "Assess evidence for the proposed security assessment plan.",
    "/kb Plan an authorized API security review.",
])
def test_plan_mention_cannot_bypass_grounding(service, query):
    engine, provider = service
    assert turn(engine, engine.store.create()["id"], query) == INSUFFICIENT
    assert not provider.prompts


def test_review_uses_one_focus_and_approved_evidence_without_memory(service):
    engine, provider = service
    cid = engine.store.create()["id"]
    from app.conversation.security_workspaces import Workspaces

    workspaces = Workspaces(engine.store)
    project = workspaces.create({"kind": "pentest", "name": "Private fixture"})["id"]
    workspaces.add(project, "context", {"text": "Private workspace contents"})
    query = f"Authentication review: session expiry @project:{project}"
    turn(engine, cid, "Earlier private session expiry note")
    provider.prompts.clear()
    engine.memory.save("project", project, "session", "Private expiry preference", confirmed=True)
    engine.knowledge.ingest_upload("internal.txt", b"Authentication review: session expiry is private.",
                                   approve=True, share=False)
    assert turn(engine, cid, query) == INSUFFICIENT
    assert not provider.prompts

    evidence = "Authentication review: session expiry is enforced by the local session manager."
    engine.knowledge.ingest_upload("approved.txt", evidence.encode(), approve=True, share=True)
    provider.reply = (json.dumps({"status": "partial", "passages": [{"citation": "K1", "quote": evidence}]}),)
    result = turn(engine, cid, query)
    assert evidence in result and "[K1] approved.txt" in result
    prompt, = provider.prompts
    assert len(prompt.history) == 1 and not prompt.memory and not prompt.references
    wire = json.dumps(prompt.messages, ensure_ascii=False)
    registry = Registry()
    assert registry.resource("authentication-review") == json.loads(prompt.history[-1]["text"].split("\n", 1)[1])["focus"]
    assert registry.resource("access-control-review").splitlines()[0] not in wire
    assert all(marker not in wire for marker in ("Earlier private", "Private expiry",
                                                 "Private workspace contents", "internal.txt", project))
    assert len(prompt.knowledge.encode()) <= GROUNDED_BUDGET["evidence_bytes"]

    provider.reply = (provider.reply[0].replace("is enforced", "is not enforced"),)
    assert turn(engine, cid, query) == INSUFFICIENT


def test_specialization_name_cannot_invoke_an_executable_operation(service):
    engine, provider = service
    result = turn(engine, engine.store.create()["id"], "/skill secure-code-review")
    assert "exact operation ID from a local approval" in result
    assert not provider.prompts
