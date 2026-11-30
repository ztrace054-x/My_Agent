import pytest
from app.conversation.context import context_budget, plan_task, select_history
from scripts.context_performance import distribution


def test_selection_preserves_owner_words_recent_turns_and_earlier_decisions():
    history = []
    for i, reply in enumerate(["old filler "*12, "We agreed to keep SQLite", "Quartz field", "unrelated detail", "recent 1", "recent 2"]):
        history.extend([dict(role="user",text=f"step {i}"),dict(role="assistant",text=reply)])
    history.append(dict(role="user",text="Quartz"))
    assert select_history(history,None) is history
    assert select_history(history,1) is history
    budget=sum(len(m["text"]) for m in history)-len(history[1]["text"])-len(history[7]["text"])
    selected=select_history(history,budget)
    assert sum(len(m["text"]) for m in selected)<=budget
    assert [m for m in selected if m["role"]=="user"]==history[::2]
    assert history[3] in selected and history[5] in selected
    assert selected[-5:]==history[-5:]
    assert history[1] not in selected and len(history)==13


@pytest.mark.parametrize("query,kind", [("Hello","conversation"),("debug this traceback","coding"),
    ("compare these options","complex reasoning"),("latest release","external research"),
    ("security review","security analysis"),("use the browser","explicit tool")])
def test_tool_plan_is_advisory(query,kind):
    assert plan_task(query).category==kind


def test_budget_and_distribution(monkeypatch):
    monkeypatch.setenv("SORA_CONTEXT_CHARS","0")
    with pytest.raises(ValueError): context_budget()
    assert distribution(range(9))["median"] is None
    assert distribution(range(20))=={"samples":20,"median":9.5,"p95":18}
