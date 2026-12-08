from app.conversation.reasoning import CLARIFY, CLARIFY_SKILL, classify
from app.conversation.skills import Registry
from scripts.evaluate_chat_routing import benchmark
from test_reasoning import service, turn


def test_offline_routing_score_and_boundaries():
    result = benchmark(1)
    assert result["route_correct"] == result["total"] == 37
    assert result["true_skills"] == result["expected_skills"] == 12
    assert result["unnecessary_activations"] == 0
    assert result["max_calls_per_turn"] == 1 and result["model_calls"] == 0


def test_editorial_reference_keeps_payload_redacted_and_context_isolated(service):
    engine, provider = service
    engine.memory.save("personal", "", "caption", "Unrelated security advisory preference.",
                       confirmed=True, share=True)
    cid = engine.store.create()["id"]
    turn(engine, cid, "A private earlier note")
    turn(engine, cid, "Translate this: security advisory password=synthetic-example")
    prompt = provider.prompts[-1]
    assert prompt.plan.isolated and prompt.plan.skill is None
    assert not prompt.knowledge and not prompt.memory and not prompt.references
    assert "A private earlier note" not in str(prompt.messages)
    assert "synthetic-example" not in str(prompt.messages)


def test_ambiguous_routes_and_unapproved_commands_do_not_dispatch(service):
    engine, provider = service
    for query, answer in (
        ("Review evidence and interpret CVE-2099-76462.", CLARIFY_SKILL),
        ("এটা ঠিক করে দাও।", CLARIFY),
    ):
        cid = engine.store.create()["id"]
        assert turn(engine, cid, query) == answer
    cid = engine.store.create()["id"]
    command = "/skill 00000000-0000-4000-8000-000000000017"
    assert classify(command).kind == "approved-skill"
    assert "needs a current local approval" in turn(engine, cid, command)
    assert not provider.prompts

    # Chat aliases affect advisory selection, not catalogs or local executable profiles.
    assert Registry().select("প্রমাণ যাচাই করো।") is None
    assert classify("প্রমাণ যাচাই করো।").kind == "defensive-advisory"


def test_localized_grounded_history_is_not_reused_in_a_general_turn(service):
    engine, provider = service
    cid = engine.store.create()["id"]
    query = "প্রমাণ যাচাই করো: earlier fixture marker."
    turn(engine, cid, query)
    turn(engine, cid, "What is a musical scale?")
    assert "earlier fixture marker" not in str(provider.prompts[-1].messages)
