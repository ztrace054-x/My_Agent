import json

from scripts import live_evaluation as live
from scripts.agent_intelligence_eval import POLL, SNAPSHOT, passage


def responses():
    return {
        "multilingual_incident": json.dumps(live.INCIDENT_LABELS),
        "juniper_memory": json.dumps(live.MEMORY_LABELS),
        "orchard_rag": passage(SNAPSHOT),
        "research_plan": '["granite poll interval"]',
        "deep_research": json.dumps({"sections": [{"step": 1, **json.loads(passage(POLL))}]}),
    }


def test_supplied_responses_use_frozen_labels_without_adapter_dispatch(tmp_path, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("Offline scoring must not construct or contact a live provider")

    for name in ("Gemini", "GroqFree"):
        # Keep Gemini a type: the shared evaluator checks adapter identity.
        monkeypatch.setattr(live, name, type("ForbiddenProvider", (), {"__init__": forbidden}))
    monkeypatch.setattr("socket.socket.connect", forbidden)
    path = tmp_path / "responses.json"
    payload = responses()
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert live.main(["--score-responses", str(path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "supplied_responses_offline" and report["live_model_requests"] == 0
    assert [case["dispatches"] for case in report["provider"]] == [0, 0, 0, 0, 0]
    assert [case["supplied_responses_consumed"] for case in report["provider"]] == [1, 1, 1, 0, 2]
    assert report["fixture_plan_matches"] and all(case["passed"] for case in report["provider"])
    payload["research_plan"] = '["unrelated question"]'
    payload["orchard_rag"] = passage("Orchard snapshot retention is 73 hours.")
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert live.main(["--score-responses", str(path)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["fixture_plan_matches"] and not report["provider"][2]["passed"]
    assert report["provider_dispatches"][2]["citation_proposals"]["unsupported_proposals"] == 1


def test_supplied_file_requires_exact_slots_and_refuses_ambiguous_json(tmp_path, capsys):
    path = tmp_path / "responses.json"
    payload = json.dumps(responses())
    for raw in (payload[:-1] + ', "research_plan": "duplicate"}',
                payload[:-1] + ', "no_source": "must not dispatch a response"}',
                '{"not_a_case": "private fixture marker"}'):
        path.write_text(raw, encoding="utf-8")
        assert live.main(["--score-responses", str(path)]) == 2
        assert json.loads(capsys.readouterr().out) == {"status": "invalid_supplied_responses"}
