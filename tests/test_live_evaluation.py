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


def test_unverified_gemini_accounting_blocks_before_credentials(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Provider setup before exact input accounting was available")

    monkeypatch.setattr(live, "Gemini", forbidden)
    assert live.main(["--provider", "gemini", "--consent"]) == 2
    assert json.loads(capsys.readouterr().out) == {"status": "evaluation_input_accounting_unverified"}


def fixture_gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-aegis-fixture")
    monkeypatch.setenv("MY_AGENT_MODEL", live.GEMINI_MODEL)
    return live.Gemini(live.TURN_SECONDS)


def test_exact_serialized_gate_covers_all_five_synthetic_dispatches(monkeypatch):
    import io
    from email.message import Message
    from types import SimpleNamespace

    provider = fixture_gemini(monkeypatch)
    seen, admitted = [], []

    class Wire:
        sock = None

        def __init__(self, host, port, timeout):
            assert (host, port) == ("generativelanguage.googleapis.com", None)
            assert timeout == 20

        def connect(self):
            assert len(admitted) == len(seen) + 1

        def close(self):
            pass

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/v1beta/openai/chat/completions"
            assert body == admitted[len(seen)]
            assert headers["Authorization"] == "Bearer synthetic-aegis-fixture"
            seen.append(body)
            messages = json.loads(body)["messages"]
            text = messages[-1]["content"]
            if "synthetic incident record" in text:
                result = json.dumps(live.INCIDENT_LABELS)
            elif "cache format" in text:
                assert MEMORY in str(messages) and PRIVATE_MEMORY not in str(messages) and OTHER_MEMORY not in str(messages)
                result = json.dumps(live.MEMORY_LABELS)
            elif text.startswith(live.PLAN):
                result = '["granite poll interval"]'
            elif "subquestions" in text and "sections" in text:
                assert POLL in text
                result = json.dumps({"sections": [{"step": 1, **json.loads(passage(POLL))}]})
            else:
                assert SNAPSHOT in str(messages)
                result = passage(SNAPSHOT)
            self.data = "".join("data: " + line + "\n\n" for line in (
                json.dumps({"choices": [{"delta": {"content": result}, "finish_reason": None}]}),
                '{"choices":[{"delta":{},"finish_reason":"stop"}]}',
                "[DONE]",
            )).encode()

        def getresponse(self):
            reader = io.BytesIO(self.data)
            headers = Message()
            headers["Content-Type"] = "text/event-stream"
            return SimpleNamespace(status=200, headers=headers, readline=reader.readline, close=reader.close)

    def exact_body_oracle(body):
        document = json.loads(body)
        assert document["messages"][0]["role"] == "system"
        assert document["messages"][0]["content"]
        admitted.append(body)
        return 4096  # Test-oracle value, not a tokenizer or a byte heuristic.

    monkeypatch.setattr("http.client.HTTPSConnection", Wire)
    report = live.evaluate(provider, [], fixture_wire_counter=exact_body_oracle)
    assert report["mode"] == "offline_wire_fixture"
    assert report["provider_complete"] and all(case["passed"] for case in report["provider"]), report["provider"]
    assert [case["dispatches"] for case in report["provider"]] == [1, 1, 1, 0, 2]
    assert len(seen) == len(admitted) == 5
    assert [json.loads(body)["max_tokens"] for body in seen] == [384, 384, 384, 256, 384]
    assert sum(row["input_token_bound"] for row in report["provider_dispatches"]) == 20480
    assert [row["payload_bytes"] for row in report["provider_dispatches"]] == list(map(len, seen))


@pytest.mark.parametrize(("mode", "reason"), [
    ("unknown", "evaluation_input_accounting_unverified"),
    ("too_large", "evaluation_input_budget"),
    ("invalid_counter", "evaluation_input_accounting_unverified"),
    ("counter_error", "evaluation_input_accounting_unverified"),
    ("total_input", "evaluation_input_budget"),
    ("total_output", "evaluation_output_budget"),
    ("request_count", "evaluation_request_budget"),
    ("too_much_planning_output", "evaluation_output_budget"),
    ("wrong_model", "evaluation_payload_not_approved"),
    ("wrong_destination", "evaluation_payload_not_approved"),
    ("malformed", "evaluation_payload_not_approved"),
    ("cancelled_during_count", "cancelled"),
    ("expired", "provider_timeout"),
])
def test_rejected_payload_does_not_enter_transport(monkeypatch, mode, reason):
    from dataclasses import replace
    from types import SimpleNamespace

    def forbidden(*args, **kwargs):
        pytest.fail("Rejected request constructed a transport")

    monkeypatch.setattr("http.client.HTTPSConnection", forbidden)
    provider = fixture_gemini(monkeypatch)
    control = live.Control(0 if mode == "expired" else 20)

    def count(body):
        if mode == "cancelled_during_count":
            control.stop("cancelled")
        if mode == "counter_error":
            raise RuntimeError("do not report counter internals")
        return 4097 if mode == "too_large" else True if mode == "invalid_counter" else 4096

    budget = live.EvaluationBudget(None if mode == "unknown" else count)
    if mode == "total_input":
        budget.input_tokens = 16385
    if mode == "total_output":
        budget.output_tokens = 1409
    if mode == "request_count":
        budget.requests = 5
    if mode == "wrong_model":
        provider.model = "gemini-unapproved"
    if mode == "wrong_destination":
        provider.config = replace(provider.config, base="https://example.invalid/v1")
    if mode == "malformed":
        provider.request_payload = lambda *args: {"model": live.GEMINI_MODEL}
    prompt = live.PLAN + "\n{}" if mode == "too_much_planning_output" else "synthetic"
    control.prompt = SimpleNamespace(messages=[{"role": "system", "content": "review"},
                                               {"role": "user", "content": prompt}])
    metered = live.MeteredProvider(provider, budget)
    previous = budget.requests, budget.input_tokens, budget.output_tokens
    with pytest.raises(ProviderFailure, match=f"^{reason}$"):
        list(metered.stream([], control))
    assert previous == (budget.requests, budget.input_tokens, budget.output_tokens)
    assert control.attempts == [] and control.preflight_payload is None
