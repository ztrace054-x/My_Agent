import json
from unittest.mock import patch

from app.conversation.engine import Engine
from app.conversation.evidence import INSUFFICIENT, UNRESOLVED_NUMERIC_CONFLICT, knowledge_answer
from app.conversation.providers import ProviderRouter
from app.conversation.retrieval import compact_evidence, json_bytes
from app.conversation.store import Store
from scripts.agent_intelligence_eval import FixtureProvider, actual_turn
from scripts.evaluate_context_selection import benchmark


def test_context_offsets_and_ambiguous_fallback():
    filler = "This unrelated introduction contains no answer. " * 3
    exact = "The buffer renewal window closes Monday."
    qualifier = "Not applicable on holidays."
    body = "\n\n".join((filler.strip(), qualifier, exact, "Ask reception.", filler.strip()))
    row = dict(body=body, excerpt_start=15, excerpt_end=15 + len(body))
    compact = compact_evidence(row, {"buffer", "renewal", "window"})
    assert compact["body"] == body[compact["excerpt_start"] - 15:compact["excerpt_end"] - 15]
    assert compact["body"] == "\n\n".join((qualifier, exact, "Ask reception."))
    assert json_bytes(compact) < json_bytes(row)
    assert compact_evidence(row, {"buffer", "renewal", "other"}) is row
    numeric_body = body.replace(filler.strip(), "Review 2 schedules.", 1)
    protected = compact_evidence({"body": numeric_body}, {"buffer", "renewal", "window"})
    assert "Review 2 schedules." in protected["body"]


def test_offline_fixture_retains_alternatives_and_citations():
    result = benchmark(1)
    assert result["documents"] == 40 and len(result["cases"]) == 24
    assert result["recall"] == 1
    assert result["decisions_correct"] == len(result["cases"])
    assert result["abstentions_correct"] == result["expected_abstentions"] == 6
    assert result["cases"]["ambiguous-site"]["source_count"] == 2
    assert result["cases"]["private-only"]["source_count"] == 0


def test_chat_abstains_on_one_sided_conflict_but_allows_both(tmp_path):
    a = "Spruce dispatch threshold is 13 items."
    b = "Spruce dispatch threshold is 20 items."

    class Provider(FixtureProvider):
        def stream(self, history, control):
            rows = json.loads(control.knowledge)
            by_quote = {row["body"]: row["citation"] for row in rows}
            result = json.loads(self.reply)
            for passage in result["passages"]:
                passage["citation"] = by_quote[passage["quote"]]
            self.prompts.append(control.prompt)
            yield json.dumps(result)

    provider = Provider()
    with patch.dict("os.environ", {}, clear=True):
        engine = Engine(Store(tmp_path / "db"), ProviderRouter(provider))
        try:
            for name, body in (("a.md", a), ("b.md", b)):
                engine.knowledge.ingest_upload(name, body.encode(), approve=True, share=True)
            query = "/kb Spruce dispatch threshold"
            def run(quotes, status="supported"):
                reply = json.dumps(dict(status=status, passages=[{"quote": quote} for quote in quotes]))
                return actual_turn(engine, provider, query, reply)[0]

            assert run((a,)) == UNRESOLVED_NUMERIC_CONFLICT
            both = run((a, b), status="conflict")
            assert f"> {a}" in both and f"> {b}" in both
            assert knowledge_answer('{"status":"supported","passages":[{"citation":"K99","quote":"fake"}]}',
                                    engine.knowledge.context("Spruce dispatch threshold")) == INSUFFICIENT
        finally:
            assert engine.shutdown()


def test_signed_scalar_conflict_and_clipped_citation(tmp_path):
    from app.conversation.evidence import evidence_answer

    first = "The storage threshold is −8 degrees."
    second = "The storage threshold is +4 degrees."
    provider = FixtureProvider()
    with patch.dict("os.environ", {}, clear=True):
        engine = Engine(Store(tmp_path / "db"), ProviderRouter(provider))
        try:
            for name, body in (("manual-a.md", first), ("manual-b.md", second)):
                engine.knowledge.ingest_upload(name, body.encode(), approve=True, share=True)
            knowledge = engine.knowledge.context("storage threshold")
            citations = {row["body"]: row["citation"] for row in json.loads(knowledge)}

            def answer(check, *passages):
                raw = json.dumps({"status": "supported", "passages": [
                    {"quote": quote, "citation": citations[source]} for source, quote in passages]})
                return check(raw, knowledge)

            assert answer(evidence_answer, (first, "8 degrees.")) == INSUFFICIENT
            assert answer(evidence_answer, (second, "4 degrees.")) == INSUFFICIENT
            assert answer(knowledge_answer, (first, first)) == UNRESOLVED_NUMERIC_CONFLICT
            both = answer(knowledge_answer, (first, first), (second, second))
            assert f"> {first}" in both and f"> {second}" in both
            assert "matching numerical statement" in both
        finally:
            assert engine.shutdown()
