import json
import pytest

from verification.identity_evidence import verify_peer_identity_events


def make_log(tmp_path, records):
    path = tmp_path / "security-events.jsonl"
    path.write_text("".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records))
    path.chmod(0o600)
    return path


def event(uid, action, operation, outcome):
    return {"timestamp": "2026-11-24T00:00:00+00:00", "uid": uid, "action": action,
            "operation_id": operation, "outcome": outcome}


def test_exact_peer_identity_events_are_required(tmp_path):
    path = make_log(tmp_path, [event(1102, "submit", "a" * 32, "pending"),
                               event(1103, "preview", "a" * 32, "denied")])
    expected = [[1102, "submit", "a" * 32, "pending"],
                [1103, "preview", "a" * 32, "denied"]]
    assert verify_peer_identity_events(path, expected) == 2


def test_missing_peer_identity_event_fails_closed(tmp_path):
    path = make_log(tmp_path, [event(1102, "submit", "a" * 32, "pending")])
    with pytest.raises(ValueError, match="Missing required"):
        verify_peer_identity_events(path, [[1103, "preview", "a" * 32, "denied"]])


def test_symlinked_peer_identity_log_is_rejected(tmp_path):
    real = make_log(tmp_path, [event(1102, "submit", "a" * 32, "pending")])
    link = tmp_path / "linked.jsonl"
    link.symlink_to(real)
    with pytest.raises(OSError):
        verify_peer_identity_events(link, [[1102, "submit", "a" * 32, "pending"]])


def test_invalid_expected_identity_event_is_rejected(tmp_path):
    path = make_log(tmp_path, [event(1102, "submit", "a" * 32, "pending")])
    with pytest.raises(ValueError, match="Invalid expected"):
        verify_peer_identity_events(path, [[True, "submit", "a" * 32, "pending"]])


def test_r6_uses_a_distinct_allowlisted_reviewer_and_restores_access(monkeypatch):
    from pathlib import Path

    from verification.acceptance import Acceptance

    runner = Acceptance.__new__(Acceptance)
    runner.roles = {
        "reviewer": {"uid": 1102, "gid": 1102, "groups": [1102, 1983]},
        "submitter": {"uid": 1101, "gid": 1101, "groups": [1101, 1983]},
        "outsider": {"uid": 1103, "gid": 1103, "groups": [1103]},
        "service": {"uid": 1100, "gid": 1100, "groups": [1100, 1983]},
    }
    runner.gid = 1983
    runner.python = Path("/opt/test-venv/bin/python")
    original = {"reviewers": [1102], "submitters": [1101]}
    calls = []

    def action(role, command, data=None, *, supplementary_groups=None):
        calls.append(("action", role, command, data, supplementary_groups))
        return {"matched": 1}

    def as_role(role, *args, data=None, parse=True, supplementary_groups=None):
        calls.append(("as_role", role, args, supplementary_groups))
        return [1103, 1103, [1103, 1983]]

    def request(role, expected, action_name, *, supplementary_groups=None, **fields):
        calls.append(("request", role, expected, action_name, fields, supplementary_groups))
        return {"status": "blocked"}

    monkeypatch.setattr(runner, "action", action)
    monkeypatch.setattr(runner, "as_role", as_role)
    monkeypatch.setattr(runner, "request", request)
    runner.second_reviewer("a" * 32, original)

    assert calls[0][1:4] == ("service", "access", {"reviewers": [1102, 1103], "submitters": [1101]})
    assert calls[1][1] == "outsider" and calls[1][3] == [1983]
    assert calls[2][1:4] == ("outsider", "blocked", "preview")
    assert calls[2][4] == {"operation_id": "a" * 32} and calls[2][5] == [1983]
    assert calls[3][1:4] == ("service", "identity_evidence", [[1103, "preview", "a" * 32, "denied"]])
    assert calls[4][1:4] == ("service", "access", original)


def test_r6_restores_original_access_after_failed_attempt(monkeypatch):
    from verification.acceptance import Acceptance

    runner = Acceptance.__new__(Acceptance)
    runner.roles = {"outsider": {"uid": 1103, "gid": 1103}}
    runner.gid = 1983
    original = {"reviewers": [1102], "submitters": [1101]}
    calls = []

    def action(role, command, data=None, *, supplementary_groups=None):
        calls.append(data)
        return {}

    def as_role(*args, **kwargs):
        return [1103, 1103, [1103, 1983]]

    def request(*args, **kwargs):
        raise RuntimeError("synthetic transport failure")

    monkeypatch.setattr(runner, "action", action)
    monkeypatch.setattr(runner, "as_role", as_role)
    monkeypatch.setattr(runner, "request", request)
    with pytest.raises(RuntimeError, match="synthetic transport"):
        runner.second_reviewer("b" * 32, original)
    assert calls == [
        {"reviewers": [1102, 1103], "submitters": [1101]},
        original,
    ]


def test_temporary_r6_command_drops_privileges_and_sets_only_fixture_groups():
    from pathlib import Path

    from verification.acceptance import Acceptance

    runner = Acceptance.__new__(Acceptance)
    runner.roles = {"outsider": {"uid": 1103, "gid": 1103, "groups": [1103]}}
    runner.gid = 1983
    runner.python = Path("/opt/test-venv/bin/python")
    command = runner.command("outsider", "-c", "pass", supplementary_groups=[1983])
    assert command[:2] == ["setpriv", "--reuid"]
    assert "--regid" in command and "--groups" in command
    assert command[command.index("--groups") + 1] == "1103,1983"
    assert "--bounding-set=-all" in command
    assert "--inh-caps=-all" in command
    assert "--ambient-caps=-all" in command
    assert "--no-new-privs" in command
