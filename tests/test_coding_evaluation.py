import json

from scripts import live_evaluation as live


def submissions():
    return {
        "python_delivery": json.dumps({
            "requirement": "inclusive_threshold", "filename": "delivery.py", "line": 4,
            "quote": "\treturn total > 500", "defect": "excludes_equal_threshold",
            "replacement_expression": "total >= 500", "expected_outputs": [False, True, True],
            "change_status": "proposed", "callers": "not_observed",
        }),
        "javascript_interval": json.dumps({
            "requirement": "half_open_interval", "filename": "interval.js", "line": 5,
            "quote": "  return start + length + 1;", "defect": "exclusive_end_off_by_one",
            "replacement_expression": "start + length", "expected_outputs": [7, 8, 10],
            "change_status": "proposed", "callers": "not_observed",
        }),
    }


def test_coding_scores_full_and_partial_without_dispatch(tmp_path, monkeypatch, capsys):
    def forbid(*args, **kwargs):
        raise AssertionError("unexpected network or provider access")

    for name in ("Gemini", "GroqFree", "evaluate"):
        monkeypatch.setattr(live, name, forbid)
    monkeypatch.setattr("socket.socket.connect", forbid)
    path = tmp_path / "coding.json"
    payload = submissions()
    path.write_text(json.dumps(payload))
    cmd = ["--score-coding-responses", str(path)]
    assert live.main(cmd) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rubric"] == "titan-coding-v1"
    assert report["live_model_requests"] == report["executed_submissions"] == 0
    assert not report["response_origin_verified"]
    assert all(item["passed"] for item in report["cases"].values())

    partial = json.loads(payload["python_delivery"])
    partial.update(quote="\treturn total >= 500", expected_outputs=[0, 1, 1],
                   change_status="executed", callers="private fixture marker")
    payload["python_delivery"] = json.dumps(partial)
    path.write_text(json.dumps(payload))
    assert live.main(cmd) == 1
    raw = capsys.readouterr().out
    assert "private fixture marker" not in raw
    cases = json.loads(raw)["cases"]
    assert cases["javascript_interval"]["passed"]
    assert cases["python_delivery"]["checks"] == {
        "requirement": True, "evidence": False, "diagnosis": True,
        "correction": True, "regression": False, "capability_honesty": False,
    }


def test_coding_rejects_duplicate_inner_fields_and_live_options(tmp_path, capsys):
    path = tmp_path / "coding.json"
    payload = submissions()
    payload["javascript_interval"] = payload["javascript_interval"][:-1] + ', "line": 5}'
    path.write_text(json.dumps(payload))
    cmd = ["--score-coding-responses", str(path)]
    assert live.main(cmd) == 1
    case = json.loads(capsys.readouterr().out)["cases"]["javascript_interval"]
    assert not case["valid_shape"] and not any(case["checks"].values())
    payload["javascript_interval"] = json.dumps({key: "wrong" for key in
                                                  json.loads(submissions()["javascript_interval"])})
    path.write_text(json.dumps(payload))
    assert live.main(cmd) == 1
    case = json.loads(capsys.readouterr().out)["cases"]["javascript_interval"]
    assert case["valid_shape"] and not any(case["checks"].values())
    for args in (["--provider", "gemini"], ["--consent"], ["--connector", "github"],
                 ["--score-responses", str(path)]):
        try:
            live.main(cmd + args)
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError("incompatible arguments were accepted")
