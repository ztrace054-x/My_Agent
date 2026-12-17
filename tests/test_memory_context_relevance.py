import json

import pytest

from app.conversation.memory import Memory
from app.conversation.store import Store
from scripts.evaluate_memory_context import benchmark


def test_multilingual_context_retains_labels_temporal_rules_and_isolation():
    result = benchmark(1)
    assert result["records"] == 47 and len(result["cases"]) == 27
    assert result["relevant"] == result["expected"] == 25
    assert result["returned"] <= 30
    assert result["stale_rejected"] == result["stale_checks"] == 6
    assert result["model_calls"] == 0


def test_singleton_pruning_preserves_explicit_topic_conflicts_and_corrections(tmp_path):
    memory = Memory(Store(tmp_path / "state.db").tx, embedder=None)

    def save(category, topic, text, **options):
        return memory.save(category, "alder", topic, text, confirmed=True, share=True, **options)

    primary = "Ridge cabinet renewal happens every April."
    disputed = "Renewal instead occurs in July."
    corrected = "The renewal announcement is now bilingual."
    distraction = "A poster about garden renewal was printed."
    save("decision", "calendar", primary)
    save("task", "calendar", disputed)
    ident = save("task", "memo", "The renewal announcement was printed in one language.")
    with pytest.raises(ValueError, match="stale version"):
        save("task", "memo", corrected, ident=ident, version=2, feedback=True)
    save("task", "memo", corrected, ident=ident, version=1, feedback=True)
    save("task", "poster", distraction)

    context = memory.context("Ridge cabinet renewal @project:alder", [], 4, 2200)
    rows = json.loads(context)
    assert {row["content"] for row in rows} == {primary, disputed, corrected}
    correction = next(row for row in rows if row["content"] == corrected)
    assert (correction["id"], correction["source"], correction["version"]) == (ident, "owner-feedback", 2)
    assert any(row["content"] == distraction for row in memory.search("renewal", "alder", shared=True))
    assert memory.context("renewal @project:alder", [], 4, 2200)


def test_only_packed_matches_can_suppress_singletons(tmp_path):
    memory = Memory(Store(tmp_path / "state.db").tx, embedder=None)
    primary = "Ridge cabinet renewal occurs in spring. " + "This booklet describes public displays. " * 18
    fallback = "Renewal is ordered through reception."
    memory.save("personal", "", "wide", primary, confirmed=True, share=True)
    memory.save("personal", "", "brief", fallback, confirmed=True, share=True)
    rows = json.loads(memory.context("Ridge cabinet renewal", [], 3, 450))
    assert [row["content"] for row in rows] == [fallback]


@pytest.mark.parametrize("term", ["renewal", "তারিখ"])
def test_tail_can_veto_but_never_admit_project_memory(tmp_path, term):
    memory = Memory(Store(tmp_path / "toy.db").tx, embedder=None)
    for project in ("cedar", "maple", "summer-bay"):
        memory.save("decision", project, "date", project + " renewal তারিখ 2030", confirmed=True, share=True)
    for n in (60, 61, 65):
        prefix = "project cedar " + term + " " + "detail " * n
        assert "cedar" in memory.context(prefix, [], 4, 2400)
        for suffix in ("project maple", "summer bay"):
            assert memory.recall_scope(prefix + suffix) is None
            assert not memory.context(prefix + suffix, [], 4, 2400)
    assert not memory.context(term + " " + "detail " * 66 + "project maple", [], 4, 2400)
    assert "cedar" in memory.context(prefix + "@project:cedar", [], 4, 2400)
