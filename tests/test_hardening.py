import json

import pytest
from langgraph.types import Command

from app import __main__ as cli
from app.core.config import read_json
from app.security.redaction import redact_evidence
from app.workflows.review import build_review_graph


@pytest.mark.parametrize(("text", "expected"), [
    ("api_key=fixture-value", "api_key=[REDACTED]"),
    ("Authorization: Bearer fixture.token", "Authorization: [REDACTED]"),
    ('password="fixture phrase"', "password=[REDACTED]"),
    ("client_secret: fixture-value", "client_secret: [REDACTED]"),
    ("\x1b[31mUseful\x1b[0m\x00\x07\u202e text\n", "Useful text\n"),
    ("Useful inventory notes", "Useful inventory notes"),
])
def test_redaction(text, expected):
    assert redact_evidence(text) == expected
    assert redact_evidence(expected) == expected


@pytest.mark.parametrize(("content", "reason"), [
    ('{"allowed_assets":[],"allowed_assets":["fixture"]}', "Duplicate JSON key"),
    ('{"nested":{"a":1,"a":2}}', "Duplicate JSON key"),
    ('{"allowed_assets":', "Malformed UTF-8 JSON"),
    ('{"allowed_assets":NaN}', "Nonfinite JSON number"),
])
def test_strict_json(tmp_path, content, reason):
    path = tmp_path / "config.json"
    path.write_text(content)
    with pytest.raises(ValueError, match=reason):
        read_json(path)


def test_unexpected_error_is_structured(monkeypatch, capsys):
    def fail():
        raise RuntimeError("password=fixture-value")

    monkeypatch.setattr(cli, "run", fail)
    assert cli.main() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err) == {"status": "error", "error_category": "unexpected_error"}


def test_checkpoint_and_report_are_redacted():
    review = build_review_graph({"allowed_assets": ["fixture"]})
    config = {"configurable": {"thread_id": "fixture"}}
    start = review.invoke(
        {"asset_id": "fixture", "observation": "Useful password=fixture-value\x07"},
        config=config,
    )
    assert start["__interrupt__"][0].value["observation"] == "Useful password=[REDACTED]"
    assert "draft" not in start
    result = review.invoke(
        Command(resume={"reviewer": "api_key=fixture-value", "accepted": True}),
        config=config,
    )
    assert result["status"] == "drafted"
    assert "Useful password=[REDACTED]" in result["draft"]
    for snapshot in review._graph.get_state_history(config):
        assert "fixture-value" not in repr(snapshot)


def test_resume_requires_correct_pending_thread():
    review = build_review_graph({"allowed_assets": ["fixture"]})
    config = {"configurable": {"thread_id": "fixture"}}
    other = {"configurable": {"thread_id": "other"}}
    approval = Command(resume={"accepted": True, "reviewer": "Tester"})
    assert review.invoke(approval, config=config) == {"status": "invalid_transition"}
    sample = {"asset_id": "fixture", "observation": "Note"}
    assert "__interrupt__" in review.invoke(sample, config=config)
    assert review.invoke(approval, config=other) == {"status": "invalid_transition"}
    assert review.invoke(sample, config=config) == {"status": "invalid_transition"}
    assert review.invoke(Command(update={"status": "approved"}, goto="draft_report"),
                         config=config) == {"status": "invalid_transition"}
    assert review.invoke(approval, config=config)["status"] == "drafted"
    assert review.invoke(approval, config=config) == {"status": "invalid_transition"}


@pytest.mark.parametrize(("stdin", "status"), [("", "cancelled"), ("Tester\nno\n", "declined")])
def test_cli_without_approval(monkeypatch, capsys, tmp_path, stdin, status):
    from io import StringIO

    monkeypatch.setattr("sys.stdin", StringIO(stdin))
    monkeypatch.setattr("sys.argv", [
        "app", "--scope", "config/scope.example.json", "--input", "config/review.example.json",
        "--audit-db", str(tmp_path / "audit.sqlite3")
    ])
    assert cli.main() == 2
    captured = capsys.readouterr()
    assert "Defensive review draft" not in captured.out
    assert json.loads(captured.err)["status"] == status


def test_cli_blocks_invalid_scope_before_prompt(tmp_path, monkeypatch, capsys):
    scope = tmp_path / "scope.json"
    scope.write_text('{"allowed_assets":[]}')
    monkeypatch.setattr("sys.argv", [
        "app", "--scope", str(scope), "--input", "config/review.example.json"
    ])
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected approval prompt"))
    assert cli.main() == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert json.loads(captured.err)["status"] == "blocked"
