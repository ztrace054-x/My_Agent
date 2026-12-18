import json

import pytest

from app.conversation import nexus_tools as nt


def local_run(scope, *, authorized=lambda: True, cancelled=lambda: False):
    return nt.ToolRun(scope, authorized=authorized, cancelled=cancelled)


def tool(run, args, *, name="calculate", call="call_1", terminal=True):
    payload = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
    return run.execute(name, call, payload, terminal=terminal)


def test_calculator_scope_schema_preserves_exact_existing_wire_contract():
    scope = nt.calculator_scope("12+6")
    schema = scope.wire_function()
    assert schema == {
        "name": "calculate", "description": "Exact arithmetic.", "strict": True,
        "parameters": {"type": "object", "additionalProperties": False, "required": ["expression"],
                       "properties": {"expression": {"type": "string", "enum": ["12+6"]}}},
    }
    schema["parameters"]["properties"]["expression"]["enum"].append("7+8")
    assert scope.wire_function()["parameters"]["properties"]["expression"]["enum"] == ["12+6"]
    with pytest.raises(TypeError):
        nt.REGISTRY["extra"] = nt.REGISTRY["calculate"]


@pytest.mark.parametrize(("expression", "expected"), [
    ("(12 + 6) / 3", "6"), ("2/3", "2/3"), ("-3/2", "-1.5"), ("0", "0"),
])
def test_exact_calculator_receipt(expression, expected):
    run = local_run(nt.calculator_scope(expression))
    receipt = tool(run, {"expression": expression})
    assert (receipt.name, receipt.version, receipt.call_id) == ("calculate", 1, "call_1")
    untrusted = receipt.result()
    untrusted["value"] = "999"
    assert receipt.result() == {"value": expected}
    assert tool(run, {"expression": expression}) is receipt


@pytest.mark.parametrize("args", [
    '{"expression":"7+8","expression":"1+2"}',
    '{"expression":"7+8","extra":true}',
    '{"expression":["7+8"]}',
    '{"expression":false}',
    '{"expression":NaN}',
    '{"expression":"1+2"}',
    '{"expression":"7+8"',
    "null",
    '{"expression":"\\ud800"}',
    '{"expression":"7+8","padding":"' + 'দ' * 400 + '"}',
])
def test_arguments_fail_closed_before_execution(args, monkeypatch):
    run = local_run(nt.calculator_scope("7+8"))
    monkeypatch.setattr(nt, "compute", lambda _expr: pytest.fail("invalid call executed"))
    with pytest.raises(nt.ToolRejected, match="invalid_tool_arguments"):
        tool(run, args)


@pytest.mark.parametrize(("name", "call", "terminal", "code"), [
    ("calculate", "call_1", False, "incomplete_stream"),
    ("calculate", "call_1", 1, "incomplete_stream"),
    ("unknown", "call_1", True, "invalid_tool_call"),
    ("calculate", "bad ID", True, "invalid_tool_call"),
    ("calculate", "a" * 129, True, "invalid_tool_call"),
])
def test_terminal_and_identifier_guards(name, call, terminal, code, monkeypatch):
    run = local_run(nt.calculator_scope("7+8"))
    monkeypatch.setattr(nt, "compute", lambda _expr: pytest.fail("invalid call executed"))
    with pytest.raises(nt.ToolRejected, match=code):
        tool(run, {"expression": "7+8"}, name=name, call=call, terminal=terminal)


def test_replay_does_not_execute_twice_or_bypass_revocation(monkeypatch):
    counter = []
    state = {"authorized": True}
    run = local_run(nt.calculator_scope("7+8"), authorized=lambda: state["authorized"])
    compute = nt.compute

    def counted(expr):
        counter.append(expr)
        return compute(expr)

    monkeypatch.setattr(nt, "compute", counted)
    receipt = tool(run, {"expression": "7+8"})
    assert tool(run, '{"expression": "7+8"}') is receipt
    with pytest.raises(nt.ToolRejected, match="tool_call_conflict"):
        tool(run, {"expression": "1+2"})
    with pytest.raises(nt.ToolRejected, match="tool_budget_exhausted"):
        tool(run, {"expression": "7+8"}, call="call_2")
    state["authorized"] = False
    with pytest.raises(nt.ToolRejected, match="tool_permission_denied"):
        tool(run, {"expression": "7+8"})
    assert counter == ["7+8"]


def test_cancel_before_execution_and_before_result(monkeypatch):
    state = {"cancelled": True, "ran": 0}

    def compute(expr):
        state["ran"] += 1
        state["cancelled"] = True
        return "15"

    monkeypatch.setattr(nt, "compute", compute)
    run = local_run(nt.calculator_scope("7+8"), cancelled=lambda: state["cancelled"])
    with pytest.raises(nt.ToolRejected, match="tool_cancelled"):
        tool(run, {"expression": "7+8"})
    assert state["ran"] == 0
    state["cancelled"] = False
    with pytest.raises(nt.ToolRejected, match="tool_cancelled"):
        tool(run, {"expression": "7+8"})
    state["cancelled"] = False
    with pytest.raises(nt.ToolRejected, match="tool_budget_exhausted"):
        tool(run, {"expression": "7+8"})
    assert state["ran"] == 1


def test_concurrent_identical_call_correlates_one_receipt(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    calls = []
    run = local_run(nt.calculator_scope("7+8"))
    start = Barrier(2)

    def dispatch():
        start.wait(timeout=3)
        return tool(run, {"expression": "7+8"})

    def counted(expr):
        calls.append(expr)
        return "15"

    monkeypatch.setattr(nt, "compute", counted)
    with ThreadPoolExecutor(2) as pool:
        a, b = (pool.submit(dispatch) for _ in range(2))
        assert a.result(timeout=3) is b.result(timeout=3)
    assert calls == ["7+8"]


@pytest.mark.parametrize(("expression", "error"), [("1/0", "division_by_zero"), ("1**2", "invalid_arithmetic")])
def test_local_calc_failure_is_classified_and_does_not_retry(expression, error):
    run = local_run(nt.calculator_scope(expression))
    with pytest.raises(nt.ToolRejected, match=error):
        tool(run, {"expression": expression})
    with pytest.raises(nt.ToolRejected, match="tool_budget_exhausted"):
        tool(run, {"expression": expression})


def test_number_output_is_validated_not_trusted(monkeypatch):
    monkeypatch.setattr(nt, "compute", lambda _: "non-numeric")
    with pytest.raises(nt.ToolRejected, match="invalid_tool_output"):
        tool(local_run(nt.calculator_scope("7+8")), {"expression": "7+8"})


@pytest.mark.parametrize(("raw", "label", "expected"), [
    ('label,value\n"one,two",2\nplain,4\nlast,6\n', "value", ("2", "6", "4", "4")),
    ("বিভাগ,মান\nপ্রথম,০.১\nদ্বিতীয়,০.৩\nতৃতীয়,০.৫\n", "মান", ("1/10", "1/2", "3/10", "2/5")),
])
def test_local_csv_exact_statistics_and_original_source_receipt(raw, label, expected):
    from hashlib import sha256

    data = raw.encode()
    scope = nt.csv_scope("synthetic_1", label, data)
    with pytest.raises(nt.ToolRejected, match="provider_unsupported_capability"):
        scope.wire_function()
    run = local_run(scope)
    receipt = tool(run, {"source_ref": "synthetic_1", "column": label}, name="csv_statistics")
    low, high, mean, spread = expected
    assert receipt.result() == {
        "count": 3, "min": low, "max": high, "mean": mean, "range": spread,
        "source_sha256": sha256(data).hexdigest(),
    }
    assert raw not in repr(receipt) and "synthetic_1" not in repr(receipt)


@pytest.mark.parametrize(("data", "code"), [
    (b"x,x\na,3", "invalid_csv"),
    (b"x, x\na,3", "invalid_csv"),
    (b'x,y\n"open,3', "invalid_csv"),
    (b"x,y\na,3,4", "invalid_csv"),
    (b"x,y\na,\x00", "invalid_csv"),
    (b"x,y\na,\xff", "invalid_csv"),
    (b"z,y\na,3", "csv_column_missing"),
    (b"x,y", "csv_no_rows"),
    (b"x,y\nb,a", "invalid_csv_number"),
    (b"x,y\nb,NaN", "invalid_csv_number"),
    (b"x,y\nb,=1+2", "invalid_csv_number"),
    (b"x,y\nb,3e80", "invalid_csv_number"),
    (b"x,y\n" + b"1,a\n" * 251, "csv_limit"),
])
def test_csv_reports_one_precise_failure_not_partial_numbers(data, code):
    run = local_run(nt.csv_scope("id", "x", data))
    with pytest.raises(nt.ToolRejected, match=code):
        tool(run, {"source_ref": "id", "column": "x"}, name="csv_statistics")


@pytest.mark.parametrize(("ref", "column", "raw"), [
    ("../some-file", "x", b"x\n1"), ("https://example.test/a", "x", b"x\n1"),
    ("id", "", b"x\n1"), ("id", "\ud800", b"x\n1"),
    ("id", "x", b""), ("id", "x", b"x" * (nt.MAX_ARTIFACT_BYTES + 1)),
])
def test_csv_scope_requires_opaque_ref_and_bounded_bytes(ref, column, raw):
    with pytest.raises(nt.ToolRejected, match="invalid_tool_arguments"):
        nt.csv_scope(ref, column, raw)


def test_csv_permission_and_column_remain_pinned(monkeypatch):
    scope = nt.csv_scope("id", "a", b"a,b\n2,3")
    monkeypatch.setattr(nt, "_csv_statistics", lambda *_: pytest.fail("outside scope executed"))
    with pytest.raises(nt.ToolRejected, match="tool_permission_denied"):
        tool(local_run(scope, authorized=lambda: False), {"source_ref": "id", "column": "a"},
             name="csv_statistics")
    with pytest.raises(nt.ToolRejected, match="invalid_tool_arguments"):
        tool(local_run(scope), {"source_ref": "id", "column": "b"}, name="csv_statistics")
