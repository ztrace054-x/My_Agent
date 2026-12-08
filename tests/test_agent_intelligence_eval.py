from scripts.agent_intelligence_eval import benchmark


def test_offline_quality_and_cost_contract():
    result = benchmark(1)
    assert result["mode"] == "deterministic_offline"
    assert result["live_model_calls"] == 0
    assert result["provider_token_usage"] is None
    assert result["passed"] == result["case_samples"], [
        name for name, case in result["cases"].items() if case["passed"] != case["samples"]
    ]
    assert result["scores"]["fixture_factual_accuracy"] == 1
    assert result["scores"]["retrieval_precision_at_3"] >= 0.5
    assert result["scores"]["retrieval_recall_at_3"] == 1
    assert result["totals"]["planner_gates_checked"] == result["totals"]["planner_gates_passed"] == 3
    for name in ("abstain_without_evidence", "clarify_without_model", "skill_without_approval"):
        assert result["cases"][name]["counters"]["fixture_model_calls"] == 0
    assert result["cases"]["supported_snapshot"]["counters"]["prompt_bytes"] > 0
