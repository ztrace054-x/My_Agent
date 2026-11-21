import pytest
from langgraph.types import Command

from app.workflows.review import build_review_graph


@pytest.fixture
def graph():
    return build_review_graph({"allowed_assets": ["inventory"]})


def test_out_of_scope_stops(graph):
    result = graph.invoke(
        {"asset_id": "inventory-other", "observation": "Sample"},
        config={"configurable": {"thread_id": "outside"}},
    )
    assert result["status"] == "out_of_scope"
    assert "__interrupt__" not in result
    assert "draft" not in result


@pytest.mark.parametrize("config", [{}, {"allowed_assets": []}, {"allowed_assets": ["*"]}])
def test_bad_allowlist_blocks(config):
    with pytest.raises(ValueError):
        build_review_graph(config)


@pytest.mark.parametrize(
    ("decision", "status"),
    [
        ({"accepted": True, "reviewer": "Reviewer"}, "drafted"),
        ({"accepted": False, "reviewer": "Reviewer"}, "declined"),
        ({"accepted": "yes", "reviewer": "Reviewer"}, "invalid_approval"),
        ({"accepted": True, "reviewer": " "}, "invalid_approval"),
    ],
)
def test_human_review(graph, decision, status):
    config = {"configurable": {"thread_id": "review"}}
    first = graph.invoke({"asset_id": "inventory", "observation": "Sample"}, config=config)
    assert first["__interrupt__"][0].value["observation"] == "Sample"
    assert "draft" not in first
    result = graph.invoke(Command(resume=decision), config=config)
    assert result["status"] == status
    if status == "drafted":
        assert "Sample" in result["draft"]
        assert result["approval"]["reviewer"] == "Reviewer"
        assert result["approval"]["recorded_at"].endswith("+00:00")
    else:
        assert "draft" not in result
