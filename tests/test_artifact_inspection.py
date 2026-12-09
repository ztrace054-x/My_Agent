"""Exercise the real worker and the opt-in grounded review without live services."""
import hashlib
import json
import os
import uuid
from dataclasses import replace

import pytest

from app.conversation import skill_execution as skill
from app.conversation.skills import Registry
from app.conversation.workspace_tools import MAX_INPUT, READ_PERMISSION, valid_output
from test_reasoning import service, turn
from test_vulnerability_intelligence import CVE, KEV, intel

PRIVATE = "fixture-credential-value"


def planned(root, intent, name, data):
    root.mkdir(mode=0o700, exist_ok=True)
    path = root / name
    path.write_bytes(data)
    path.chmod(0o600)
    plan = skill.plan_task(Registry(), intent, root, name, str(uuid.uuid4()),
                           artifact_sha256=hashlib.sha256(data).hexdigest())
    return plan, skill.Approval(plan, plan.digest(), frozenset({READ_PERMISSION}), True), path


@pytest.mark.parametrize(("intent", "name", "data", "expected"), [
    ("secure code review", "service.py",
     f'import os\nassert True\nraise RuntimeError("{PRIVATE}")\n'.encode(),
     {"imports": 1, "assert_statements": 1, "bare_exception_handlers": 0, "lines": 3}),
    ("dependency security review", "requirements.txt",
     f'example==1.2.3\n-r /sensitive.txt\nexternal @ https://{PRIVATE}@example.invalid/package\n'.encode(),
     {"declarations": 3, "exact_pins": 1, "other_declarations": 2}),
    ("dependency security review", "package.json",
     b'{"scripts":{"install":"exit 5"},"dependencies":{"pkg":"2.3.4","other":"^1.0.0"}}',
     {"declarations": 2, "exact_pins": 1, "other_declarations": 1}),
    ("security configuration review", "settings.json",
     json.dumps({"debug": True, "verify_tls": False, "secure_cookies": True, "password": PRIVATE}).encode(),
     {"recognized_boolean_settings": 3, "debug_enabled": 1, "tls_verification_disabled": 1,
      "secure_cookies_disabled": 0}),
    ("web security review", "traffic.har",
     json.dumps({"log": {"version": "1.2", "entries": [
         {"request": {"method": "GET", "url": f"https://example.invalid/?key={PRIVATE}",
                      "headers": [{"name": "Authorization", "value": PRIVATE}]},
          "response": {"status": 401, "content": {"text": PRIVATE}}}]}}).encode(),
     {"transactions": 1, "unavailable_status": 0, "redirects": 0, "client_errors": 1, "server_errors": 0}),
    ("security log review", "events.jsonl",
     json.dumps({"event": "access_denied", "message": PRIVATE}).encode(),
     {"events": 1, "authentication_failures": 0, "access_denials": 1, "account_lockouts": 0,
      "unclassified_events": 0}),
])
def test_inspection_only_emits_contract_fields(tmp_path, intent, name, data, expected):
    plan, approval, path = planned(tmp_path / "workspace", intent, name, data)
    journal = skill.Journal(tmp_path / "ledger")
    result = skill.execute(plan, approval, journal)
    assert result["status"] == "completed"
    step, = result["steps"]
    assert step["output"] == expected | {"sha256": plan.artifact_sha256}
    assert not valid_output(step["tool"], step["output"] | {"raw": PRIVATE})
    assert path.read_bytes() == data
    assert PRIVATE not in json.dumps(journal.status(plan.operation))


@pytest.mark.parametrize("change", ["substitute", "symlink", "hardlink", "directory-link", "oversized", "malformed"])
def test_worker_fails_closed(tmp_path, change):
    root = tmp_path / "workspace"
    root.mkdir(mode=0o700)
    (root / "nested").mkdir(mode=0o700)
    data = {"oversized": b"x" * (MAX_INPUT + 1), "malformed": b'{"debug":true,"debug":false}'}.get(change, b"{}")
    plan, approval, path = planned(root, "security configuration review", "nested/settings.json", data)
    if change == "substitute":
        path.write_bytes(b'{"debug":true}')
    elif change in {"symlink", "hardlink", "directory-link"}:
        outside = tmp_path / "outside"
        outside.mkdir(mode=0o700)
        target = path.rename(outside / path.name)
        if change == "symlink":
            path.symlink_to(target)
        elif change == "hardlink":
            os.link(target, path)
        else:
            path.parent.rmdir()
            path.parent.symlink_to(outside)
    result = skill.execute(plan, approval, skill.Journal(tmp_path / "ledger"))
    assert result["status"] == "failed"
    assert result["steps"] == []


def test_plan_rejects_traversal_wrong_types_and_missing_fingerprint(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir(mode=0o700)
    for name, sha256 in (("../test.py", "0" * 64), ("a.txt", "0" * 64), ("a.py", None)):
        with pytest.raises(skill.ExecutionError):
            skill.plan_task(Registry(), "secure code review", workspace, name, str(uuid.uuid4()),
                            artifact_sha256=sha256)
    plan, approval, _ = planned(workspace, "secure code review", "a.py", b"assert True")
    changed = replace(plan, artifact_sha256="0" * 64)
    with pytest.raises(skill.ExecutionError):
        skill.execute(changed, replace(approval, plan=changed), skill.Journal(tmp_path / "ledger"))


def test_review_requires_conversation_grant_and_packs_local_kb_and_cached_evidence(service, tmp_path, monkeypatch):
    engine, provider = service
    cid = engine.store.create()["id"]
    other = engine.store.create()["id"]
    plan, approval, _ = planned(tmp_path / "workspace", "dependency security review", "requirements.txt",
                                f"example==1.2.3\n# {PRIVATE}".encode())
    engine.skill_journal.grant(plan, approval, cid)
    command = f"/skill {plan.operation}"
    review = f"{command} review Dependency guidance for {CVE}"
    assert "current local approval" in turn(engine, other, review)
    assert "Exact pins: 1" in turn(engine, cid, command)
    assert not provider.prompts

    cache = intel.Cache(tmp_path / "intel", create=True)
    intel.refresh(cache, CVE, ("kev",), download=lambda *_: KEV)
    monkeypatch.setenv(intel.CACHE_ENV, str(cache.path.parent))
    local = f"{CVE} Fixture local evidence."
    engine.knowledge.ingest_upload("approved.txt", local.encode(), approve=True, share=True)
    provider.reply = (json.dumps({"status": "partial", "passages": [
        {"citation": "K1", "quote": "Exact pins: 1"},
        {"citation": "K2", "quote": local},
        {"citation": "K3", "quote": "Source remediation: Apply the vendor update."}]}),)
    answer = turn(engine, cid, review)
    assert all(value in answer for value in (plan.operation, plan.artifact_sha256, local, "CISA KEV"))
    prompt, = provider.prompts
    assert prompt.plan.skill == "dependency-security-review"
    assert PRIVATE not in prompt.knowledge and "requirements.txt" not in prompt.knowledge


def test_approved_review_retains_local_result_without_provider(service, tmp_path):
    engine, provider = service
    provider.configured = False
    cid = engine.store.create()["id"]
    other = engine.store.create()["id"]
    plan, approval, _ = planned(tmp_path / "workspace", "dependency security review",
                                "requirements.txt", f"example==1.2.3\n# {PRIVATE}".encode())
    engine.skill_journal.grant(plan, approval, cid)
    review = f"/skill {plan.operation} review Dependency guidance for {CVE}"
    engine.knowledge.ingest_upload("shared.txt", f"{CVE} Dependency guidance.".encode(),
                                   approve=True, share=True)
    assert "current local approval" in turn(engine, other, review)
    result = turn(engine, cid, review)
    assert "Verified local skill result" in result and "Exact pins: 1" in result
    assert "Model-assisted review was not run" in result
    assert plan.artifact_sha256 in result and PRIVATE not in result
    assert not provider.prompts
