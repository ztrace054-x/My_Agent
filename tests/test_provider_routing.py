"""Offline routing and budget checks; no provider credentials or network requests."""
import json
from dataclasses import replace
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.conversation.engine import Engine
from app.conversation.providers import Control, GroqFree, ProviderFailure, ProviderRouter
from app.conversation.routing import TurnBudget, load_profiles
from app.conversation.store import Store
from test_deep_research import Fixture as ResearchFixture
from test_owner_auth import GeminiFixture, PASSWORD, service  # noqa: F401


GEMINI = {"provider": "Gemini", "model": "fixture", "capabilities": ["chat"],
          "context_bytes": 6000, "turn_bytes": 6000, "output_tokens": 1024,
          "priority": 1, "calls": 1}
GROQ = {"provider": "GroqCloud", "model": "openai/gpt-oss-120b",
        "capabilities": ["chat", "structured", "grounded"], "context_bytes": 14000,
        "turn_bytes": 28000, "output_tokens": 2048, "priority": 9, "calls": 2}


@pytest.fixture
def router(monkeypatch, tmp_path):
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([GEMINI, GROQ]))
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-routing-fixture")
    monkeypatch.setenv("MY_AGENT_GROQ_FREE_CONFIRMED", "yes")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return ProviderRouter(GeminiFixture(), (GroqFree(3),))


def test_held_out_routing(router, tmp_path):
    engine = Engine(Store(tmp_path / "test.sqlite"), router)
    # Expected choices describe these synthetic profiles, not real vendor quality.
    fixtures = [
        ("What does idempotent mean?", 2800, 512, "simple", "Gemini"),
        ("একটা ছোট উদাহরণ দাও।", 2600, 512, "simple", "Gemini"),
        ("Summarize the supplied design notes.", 8100, 768, "simple", "GroqCloud"),
        ("Debug why the cache test fails", 3200, 512, "structured", "GroqCloud"),
        ("ফাংশনটা ডিবাগ করে টেস্ট দাও", 4200, 512, "structured", "GroqCloud"),
        ("/kb Which schedule applies?", 4850, 512, "grounded", "GroqCloud"),
        ("/research Compare the published retention policies.", 5900, 1400, "multi-stage", "GroqCloud"),
        ("/research What did the archived policy say?", 15000, 768, "multi-stage", None),
        ("Write a short explanation", 2800, 9000, "simple", None),
        ("ধন্যবাদ!", None, 512, "local", None),
        ("fix it", None, 512, "local", None),
        ("/kb", None, 512, "local", None),
    ]
    baseline = correct = 0
    for query, size, output, kind, expected in fixtures:
        result = engine.recommend_provider(query, size, output)
        candidate = (result["recommended"] or {}).get("provider")
        assert result["complexity"] == kind
        baseline += router.provider.name == expected
        correct += candidate == expected
    assert (baseline, correct, len(fixtures)) == (2, 12, 12)
    assert router.provider.name == "Gemini" and router.provider.calls == 0


def test_availability_feedback(router):
    groq = router.options["GroqCloud"]
    before = router.recommend("structured", ("structured",), 1, 4000, 512)
    assert before["recommended"]["provider"] == groq.name
    groq.quota_snapshot = (monotonic(), 4, 4511)
    current = router.recommend("structured", ("structured",), 1, 4000, 512)
    assert current["recommended"] is None
    assert "recent_quota_budget" in current["candidates"][0]["excluded_by"]
    groq.quota_snapshot = (monotonic() - 31, 4, 4511)
    assert router.recommend("structured", ("structured",), 1, 4000, 512)["recommended"]
    groq.marker.parent.mkdir()
    groq.marker.touch()
    assert router.availability(groq) == "quota_stopped"
    assert router.recommend("structured", ("structured",), 1, 4000, 512)["recommended"] is None
    groq.marker.unlink()
    groq.confirmed = False
    assert router.availability(groq) == "free_plan_unconfirmed"
    router.provider._auth_retry_after = monotonic() + 5
    assert router.availability(router.provider) == "auth_cooldown"
    router.provider._auth_retry_after = 0
    router.provider._quota_retry_after = monotonic() + 5
    assert router.availability(router.provider) == "quota_cooldown"


@pytest.mark.parametrize("rows", [[GEMINI, GEMINI], [GEMINI | {"calls": True}],
                                  [GEMINI | {"capabilities": [{"chat": True}]}],
                                  [GEMINI | {"base_url": "https://example.invalid"}]])
def test_invalid_profiles_fail_closed(monkeypatch, rows):
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps(rows))
    with pytest.raises(ValueError, match="^invalid_model_profiles$"):
        load_profiles()


def test_budget_boundaries(router):
    profile = router.model_profile(router.options["GroqCloud"])
    budget = TurnBudget(profile)
    assert budget.allows(14000, 2048)
    assert not budget.allows(14001, 2048)
    assert not budget.allows(1000, 2049)
    reduced = TurnBudget(replace(profile, turn_bytes=20000), calls=1, used_bytes=13501)
    assert reduced.allows(6499, 1536)
    assert not reduced.allows(6500, 1536)
    budget.consume(14000)
    budget.consume(14000)
    assert not budget.allows(1, 128)


def test_live_path_rechecks_quota_without_transport(router):
    from app.conversation.reasoning import assemble, classify
    groq = router.options["GroqCloud"]
    control = Control(4)
    query = "Explain this cache"
    control.prompt = assemble([{"role": "user", "text": query}], classify(query), budget=32768)
    control.budgeted, control.max_output_tokens = True, 512
    groq.quota_snapshot = (monotonic(), 1, 512)
    with patch("app.conversation.providers.http.client.HTTPSConnection") as connection:
        with pytest.raises(ProviderFailure, match="provider_quota_budget"):
            list(groq.stream([], control))
    connection.assert_not_called()
    assert control.attempts == []


def test_owner_preview_consent_execution_and_local_efficiency(service, monkeypatch):
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([GEMINI | {
        "context_bytes": 6000, "turn_bytes": 6000
    }]))
    alternative = GeminiFixture()
    alternative.name = "GroqCloud"
    server, provider, req = service(options=(alternative,))
    sample = {"text": "Explain a private fixture sentence.", "context_bytes": 3500}
    assert req("POST", "provider/recommend", sample)[0] == 401
    _, cookie, _ = req("POST", "auth/login", {"password": PASSWORD})
    assert req("POST", "provider/recommend", sample, cookie, {"X-MY-Agent": "0"})[0] == 403
    status, _, data = req("POST", "provider/recommend", sample, cookie)
    assert status == 200
    assert sample["text"].encode() not in data
    assert server.engine.router.provider is provider
    assert provider.calls == alternative.calls == 0
    cid = server.engine.store.create()["id"]
    route = f"conversations/{cid}/messages"
    turn = {"text": "Explain SQLite locking.", "approved_context": True, "request_id": str(uuid4())}
    assert req("POST", route, turn, cookie)[0] == 403
    assert req("POST", route, dict(turn, approved_provider="GroqCloud"), cookie)[0] == 409

    def submit(query):
        status, _, data = req("POST", route, dict(turn, text=query, request_id=str(uuid4()),
                                                approved_provider="Gemini"), cookie)
        assert status == 202
        mid = json.loads(data)["id"]
        assert req("GET", f"messages/{mid}/events", cookie=cookie)[0] == 200
        return server.engine.store.message(mid)

    assert submit("Explain SQLite locking.")["state"] == "completed"
    # Bengali is below the character limit but above the assembled UTF-8 budget.
    assert submit("Review " + "পরীক্ষা " * 350)["error"] == "provider_budget_exceeded"
    assert provider.calls == 1 and alternative.calls == 0
    # Simulated prior execution path with the new acknowledgement shortcut disabled.
    with patch("app.conversation.engine.local_reply", return_value=None):
        assert submit("thank you")["state"] == "completed"
        assert submit("ধন্যবাদ")["state"] == "completed"
    assert provider.calls == 3
    assert submit("thank you")["text"] == "You're welcome."
    assert submit("ধন্যবাদ")["text"] == "You're welcome."
    assert provider.calls == 3 and alternative.calls == 0


def test_research_call_cap_prevents_speculative_planning(monkeypatch, tmp_path):
    monkeypatch.setenv("SORA_MODEL_PROFILES", json.dumps([GEMINI]))
    provider = ResearchFixture()
    provider.name, provider.model = "Gemini", "fixture"
    engine = Engine(Store(tmp_path / "research.sqlite"), ProviderRouter(provider))
    cid = engine.store.create()["id"]
    mid = engine.submit(cid, str(uuid4()), "/research compare backup policy documents")
    worker = engine.active.get(mid)
    if worker:
        worker[1].join(5)
    assert engine.store.message(mid)["error"] == "provider_budget_exceeded"
    assert not provider.calls
