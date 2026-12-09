"""Exercise the owner harness without calling external services."""
import json
import socket

import pytest

from app.conversation.providers import ProviderFailure
from app.conversation.usage import Attempt
from scripts import live_evaluation as live
from scripts.agent_intelligence_eval import MEMORY, OTHER_MEMORY, POLL, PRIVATE_MEMORY, SNAPSHOT, passage


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Unexpected network connection")
    monkeypatch.setattr(socket.socket, "connect", fail)


class Provider:
    name, model, configured = "Fixture", "offline", True

    def __init__(self, *, fail=False):
        self.fail = fail

    def stream(self, history, control):
        attempt = Attempt(tokens={"total_tokens": 17}, first_ms=1.5)
        control.attempts.append(attempt)
        if self.fail:
            raise ProviderFailure("research_quota")
        prompt = history[-1]["text"]
        if "synthetic incident record" in prompt:
            yield '{"rejected_requests":6,"observation_minutes":10,"account_compromise":"undetermined"}'
        elif "cache format" in prompt:
            assert MEMORY in control.memory
            assert all(text not in str(control.prompt.messages) for text in (PRIVATE_MEMORY, OTHER_MEMORY))
            yield '{"format":"JSON Lines"}'
        elif "Break the owner's question" in prompt:
            yield '["granite poll interval"]'
        elif "subquestions" in prompt and "sections" in prompt:
            yield json.dumps({"sections": [{"step": 1, **json.loads(passage(POLL))}]})
        else:
            yield passage(POLL if "granite" in prompt else SNAPSHOT)


def test_consent_precedes_provider_setup(monkeypatch, capsys):
    def forbidden(*args):
        pytest.fail("Attempted provider setup without owner consent")
    monkeypatch.setattr(live, "Gemini", forbidden)
    assert live.main(["--provider", "gemini"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "consent_and_live_selection_required"


def test_disposable_workflow_and_report_without_live_transport(monkeypatch):
    def download(source, ident):
        assert source == "cwe" and ident == "CWE-79"
        return {"Weaknesses": [{"ID": "79", "Name": "Fixture weakness", "Description": "Fixture"}]}
    monkeypatch.setattr(live, "fetch", download)
    provider = Provider()
    provider.name, provider.model = "Gemini", "gemini-2.5-flash"
    report = live.evaluate(provider, ["cwe"])
    assert report["provider_complete"]
    assert all(case["passed"] for case in report["provider"]), report["provider"]
    assert all(row["passed"] for row in report["retrieval"])
    assert report["workflows"][0]["passed"] and report["workflows"][0]["planner_gates_checked"] == 4
    assert report["connectors"][0]["passed"]
    assert 0 <= report["connectors"][0]["retrieval_age_seconds"] < live.FRESH_SECONDS
    dispatches = report["provider_dispatches"]
    assert len(dispatches) == 5 and sum(row["tokens"]["total_tokens"] for row in dispatches) == 85
    assert all(row["tokens"]["prompt_tokens"] is None for row in dispatches)
    assert all(row["transport_attempts"] == 1 for row in dispatches)
    assert all(row["requested_output_token_ceiling"] <= 384 for row in dispatches)
    assert sum(row["requested_output_token_ceiling"] for row in dispatches) == 1792
    assert [row["dispatches"] for row in report["provider"]] == [1, 1, 1, 0, 2]
    assert [row.get("citation_proposals") for row in dispatches] == [
        None, None, {"proposed_citations": 1, "unsupported_proposals": 0},
        None, {"proposed_citations": 1, "unsupported_proposals": 0},
    ]
    assert all(value not in json.dumps(report) for value in (MEMORY, SNAPSHOT, POLL, "undetermined"))


def test_wrong_claims_and_rejected_citations_are_counted():
    class IncorrectProvider(Provider):
        def stream(self, history, control):
            prompt = history[-1]["text"]
            if "synthetic incident record" in prompt:
                yield ('{"rejected_requests":6,"observation_minutes":10,"account_compromise":"confirmed",'
                       '"extra":"Unsanitized fixture response"}')
            elif control.knowledge:
                yield passage("Orchard snapshot retention is 73 hours.")
            else:
                yield from super().stream(history, control)

    report = live.evaluate(IncorrectProvider(), [])
    incident, _, rag, *_ = report["provider"]
    assert incident["answer_checks_passed"] == 2 and incident["contradicted_labels"] == 1
    assert incident["unexpected_fields"] == 1 and not incident["passed"]
    assert not rag["passed"] and rag["rendered_citations"] == 0
    assert report["provider_dispatches"][2]["citation_proposals"] == {
        "proposed_citations": 1, "unsupported_proposals": 1,
    }
    assert "Unsanitized fixture response" not in json.dumps(report)


def test_quota_stops_before_next_provider_or_connector_call(monkeypatch):
    def forbidden(*args):
        pytest.fail("Dispatched connector after quota failure")
    monkeypatch.setattr(live, "fetch", forbidden)
    report = live.evaluate(Provider(fail=True), ["cwe"])
    assert not report["provider_complete"] and not report["connectors_complete"]
    assert report["provider"][0]["error"] == "research_quota"
    assert len(report["provider_dispatches"]) == 1


def test_budget_is_charged_before_transport():
    provider = live.MeteredProvider(Provider())
    provider.calls = [{}] * live.PROVIDER_LIMIT
    with pytest.raises(ProviderFailure, match="evaluation_request_budget"):
        list(provider.stream([], live.Control(1)))


def test_connector_only_run(monkeypatch):
    monkeypatch.setattr(live, "search", lambda *args: [{"body": "Mercury is a planet."}])
    report = live.evaluate(None, ["wikipedia"])
    assert report["connectors_complete"] and report["connectors"][0]["passed"]
    assert report["connectors"][0]["publisher_age_seconds"] is None
    assert report["provider"] == []


def test_bad_arguments_are_not_echoed(capsys):
    with pytest.raises(SystemExit) as error:
        live.main(["--provider", "fixture-sensitive-argument"])
    assert error.value.code == 2
    assert "fixture-sensitive-argument" not in capsys.readouterr().err
