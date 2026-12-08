from math import inf

from app.conversation.retrieval import compact_span
from app.conversation.tokenizer import word_tokens
from scripts.evaluate_retrieval_relevance import benchmark


def test_compact_span_is_unordered_distinct_and_unicode_aware():
    terms = {"নথির", "সংরক্ষণ", "মেয়াদ"}
    assert compact_span(word_tokens("সংরক্ষণ মেয়াদ এই নথির সংরক্ষণ"), terms) == 4
    assert compact_span(word_tokens("নথির সংরক্ষণ মেয়াদ"), terms) == 3
    assert compact_span(word_tokens("নথির সংরক্ষণ সংরক্ষণ"), terms) == inf


def test_held_out_ranking_preserves_recall_and_boundaries():
    result = benchmark(1)
    assert result["recall_at_3"] == result["packed_recall"] == 1
    assert result["no_match_clean"]
    cases = result["cases"]
    assert cases["near-en-pump"]["found"][0] == "pump-guide"
    assert cases["near-en-access"]["found"][0] == "museum-access"
    assert set(cases["ambiguous-multi-intent"]["packed"]) == {"atlas-api", "atlas-policy"}
    assert set(cases["ambiguous-underspecified"]["expected"]) <= set(cases["ambiguous-underspecified"]["packed"])
    assert cases["near-bengali"]["found"][0] == "bn-policy"
    assert cases["near-mixed"]["found"][0] == "mixed-kb"
