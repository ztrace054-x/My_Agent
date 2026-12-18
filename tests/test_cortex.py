"""Offline acceptance of local deliverables and bounded recovery."""
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import Event

import pytest

from app.conversation import local_tasks as tasks, reasoning
from app.conversation.providers import ProviderFailure
from app.conversation.store import Problem
from app.conversation.usage import Attempt, estimate_nano_usd
from test_nexus_local_tasks import runner, execute, grant, digest, encode
from test_nexus_openai_admission import config
from test_nexus_protocol_ii import control
from test_openai_provider import wire, sse  # noqa: F401


@pytest.fixture
def runtime(tmp_path):
    return runner(tmp_path)


def compile_task(runtime, request, *sources, documents=()):
    return runtime.plan_request("alpha", "fixture", request, sources=sources, documents=documents)


def deliver(runtime, request, *sources, documents=()):
    plan = compile_task(runtime, request, *sources, documents=documents)
    assert plan.steps[-1].needs == tuple(s.key for s in plan.steps[:-1])
    result = execute(runtime, plan)
    assert result["state"] == "completed" and not result["error"], result
    assert len(result["receipts"]) == len(plan.steps)
    for key, value in result["outputs"].items():
        assert digest(encode(value)) == result["receipts"][key]["digest"]
    print("DELIVERY", encode(result).decode())
    return result["outputs"]["summary"]["result"]


def test_h01_csv(runtime):
    raw = b"x,y\n1,4\n2,9\n"
    source = deliver(runtime, "summarize csv x as json", ("a.csv", raw))["sources"]["read0"]
    assert source["result"]["mean"] == "3/2" and source["source"] == digest(raw)


def test_h02_csv_bn(runtime):
    raw = "মান\n৪\n৮\n".encode()
    report = deliver(runtime, "সিএসভি সারাংশ মান as markdown", ("a.csv", raw))
    assert '"mean": "6"' in report["markdown"] and digest(raw) in report["markdown"]


DOCS = (("old.md", b"limit: 42"), ("new.md", b"limit: 36"))
COMPARE = "compare documents as json"
CSV = "summarize csv x as json"
DATA = ("a.csv", b"x\n1\n")
CALC = "calculate 30/5 as json"


def test_h03_comparison(runtime):
    report = deliver(runtime, COMPARE, *DOCS)
    fact = report["facts"]["limit"]
    assert fact["status"] == "conflict"
    for i, (_, raw) in enumerate(DOCS):
        assert fact["values"][raw.decode()[-2:]] == [[f"read{i}", digest(raw)]]
    assert report["differences"]["read0"] == ["limit: 42"]


def test_h04_agreement(runtime):
    fact = deliver(runtime, "নথি তুলনা as json", DOCS[0], ("b.md", "limit = ৪২".encode()))["facts"]["limit"]
    assert fact["status"] == "agreement" and len(fact["values"]["42"]) == 2


def test_h05_incomplete(runtime):
    fact = deliver(runtime, COMPARE, DOCS[0], ("b.md", b"different: 42"))["facts"]["limit"]
    assert fact["status"] == "incomplete" and fact["missing"] == ["read1"]


def test_h06_assessment(runtime):
    raw = b"title,description,evidence\nNote,Owner report,Fixture\n"
    report = deliver(runtime, "review assessments as json", ("a.csv", raw), ("b.csv", raw.replace(b"\n", b"\r\n")))
    finding, = report["findings"]
    assert finding["verification"] == "unverified" and "Owner review" in finding["remediation"]
    assert len(finding["sources"]) == 2


@pytest.mark.parametrize("request_text,inputs", [
    ("contact remote server as json", ()), (COMPARE, DOCS[:1]), (CSV, (DATA, DATA)),
    (CSV, tuple((f"{i}.csv", DATA[1]) for i in range(8))),
    (CSV, (("../a.csv", DATA[1]),)), (CSV, (("https://example.org/a.csv", DATA[1]),)),
    (CSV+" and publish", (DATA,)),
], ids=[f"h{i:02}" for i in range(7, 14)])
def test_refused(runtime, request_text, inputs, monkeypatch):
    monkeypatch.setattr(runtime, "_execute", lambda *_: pytest.fail("no execution"))
    with pytest.raises(ValueError):
        compile_task(runtime, request_text, *inputs)
    with runtime.store.tx(False) as db:
        assert db.execute("SELECT count(*) FROM local_tasks").fetchone()[0] == 0


@pytest.mark.parametrize("raw", [b'{"x":1,"x":2}', b'{"y":1}'], ids=["h14", "h15"])
def test_json_no_answer(runtime, raw):
    result = execute(runtime, compile_task(runtime, "extract json x as json", ("a.json", raw)))
    assert result["state"] == "failed" and not result["outputs"] and not result["receipts"]


def project(runtime, *, project="alpha", text=b"limit: 600", memory=True):
    doc = runtime.knowledge.ingest_upload("notes.py", text, approve=True)
    runtime.knowledge.bind_source(doc, dict(project=project, edition="v1", path="notes.py"), None, approve=True)
    if memory:
        runtime.memory.save("decision", "alpha", "limit", "Correction: limit = 320", confirmed=True)
    runtime.memory.save("decision", "beta", "limit", "Correction: limit = 999", confirmed=True)
    return (doc,)


BRIEF = "compare memory and knowledge limit as json"


def test_h16_no_knowledge(runtime):
    result = execute(runtime, compile_task(runtime, BRIEF, documents=project(runtime, text=b"other")))
    assert result["state"] == "partial" and result["error"] == "missing_evidence"


def test_h17_no_memory(runtime):
    result = execute(runtime, compile_task(runtime, BRIEF, documents=project(runtime, memory=False)))
    assert result["state"] == "failed" and result["error"] == "missing_evidence"


def test_h18_correction(runtime):
    summary = deliver(runtime, BRIEF, documents=project(runtime))
    fact = summary["facts"]["limit"]
    assert fact["owner_correction"] == "320" and fact["status"] == "conflict"
    assert set(fact["values"]) == {"320", "600"}
    assert summary["sources"]["doc0"]["result"]["revision"]


def test_h19_project(runtime):
    result = execute(runtime, compile_task(runtime, BRIEF, documents=project(runtime, project="beta")))
    assert result["error"] == "denied" and not result["outputs"] and "doc0" not in result["receipts"]


def test_h20_snapshot(runtime):
    p = compile_task(runtime, CSV, DATA)
    with pytest.raises(PermissionError):
        execute(runtime, compile_task(runtime, CSV, ("a.csv", b"x\n2")), grant(p))


def test_h21_session(runtime, monkeypatch):
    monkeypatch.setattr(runtime, "_execute", lambda *_: pytest.fail("executed"))
    with pytest.raises(PermissionError):
        execute(runtime, compile_task(runtime, CALC), session="other")


def test_h22_expiry(runtime, monkeypatch):
    p = compile_task(runtime, CALC)
    clock = [1]

    def current(*_):
        clock[0] = 3
        return True
    monkeypatch.setattr(tasks, "time", lambda: clock[0])
    with pytest.raises(PermissionError):
        execute(runtime, p, replace(grant(p, current), expires=2))


def test_h23_race(runtime, monkeypatch):
    p = compile_task(runtime, CSV, DATA)
    started, release = Event(), Event()
    original, calls = runtime._execute, []

    def wait(plan, step, inputs, check):
        calls.append(step.tool)
        started.set()
        assert release.wait(5)
        return original(plan, step, inputs, check)
    monkeypatch.setattr(runtime, "_execute", wait)
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(execute, runtime, p)
        assert started.wait(5)
        try:
            with pytest.raises(tasks.ToolRejected, match="task_conflict"):
                execute(runtime, p)
        finally:
            release.set()
        assert worker.result()["state"] == "completed"
    assert calls == ["csv_statistics", "report"]


def stop_after_read(runtime, plan):
    def stop():
        with runtime.store.tx(False) as db:
            return bool(db.execute("SELECT 1 FROM local_tasks WHERE receipts!='{}'").fetchone())
    result = execute(runtime, plan, cancelled=stop)
    assert result["state"] == "cancelled" and not result["outputs"]
    return result


def test_h24_cancel(runtime):
    result = stop_after_read(runtime, compile_task(runtime, CSV, DATA))
    assert list(result["receipts"]) == ["read0"]


def test_h25_restart(tmp_path):
    child = """
import os, sys
from pathlib import Path
from test_cortex import runner, execute, compile_task, CSV, DATA
runtime = runner(Path(sys.argv[1]))
original = runtime._execute
def stop(plan, step, inputs, check):
    if step.tool == 'report':
        os._exit(17)
    return original(plan, step, inputs, check)
runtime._execute = stop
execute(runtime, compile_task(runtime, CSV, DATA))
"""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([os.getcwd(), "tests"]))
    assert subprocess.run([sys.executable, "-c", child, str(tmp_path)], env=env, timeout=20).returncode == 17
    r = runner(tmp_path)
    with r.store.tx(False) as db:
        state, receipts = db.execute("SELECT state, receipts FROM local_tasks").fetchone()
    assert state == "interrupted"
    plan = compile_task(r, CSV, DATA)
    with pytest.raises(PermissionError):
        execute(r, plan, grant(plan, lambda *_: False))
    result = execute(r, plan)
    assert result["state"] == "completed" and result["rebuilt"] == ["read0"]
    assert result["receipts"]["read0"] == json.loads(receipts)["read0"]
    assert result["outputs"]["summary"]["result"]["sources"]["read0"]["result"]["mean"] == "1"
    print("DELIVERY", encode(result).decode())


def test_h26_changed_read(runtime, monkeypatch):
    plan = compile_task(runtime, CSV, DATA)
    before = stop_after_read(runtime, plan)
    monkeypatch.setattr(runtime, "_execute", lambda *_: {"mean": "different"})
    result = execute(runtime, plan)
    assert result["error"] == "verified_result_required" and result["receipts"] == before["receipts"]
    assert not result["outputs"]


def test_h27_dynamic(runtime):
    plan = compile_task(runtime, BRIEF, documents=project(runtime))
    stop_after_read(runtime, plan)
    assert execute(runtime, plan)["error"] == "fresh_task_required"


def test_h28_contention(runtime, monkeypatch):
    # Hold a genuine SQLite reader exactly across the receipt commit.
    tx = runtime.store.tx
    writes = []

    @contextmanager
    def scheduled(write=True, **kwargs):
        if write:
            writes.append(1)
        if write and len(writes) == 4:
            with closing(sqlite3.connect(runtime.store.path)) as other:
                other.execute("BEGIN")
                assert other.execute("SELECT state FROM local_tasks").fetchone()[0] == "verifying"
                with tx(timeout=0) as db:
                    yield db
        else:
            with tx(write, **kwargs) as db:
                yield db
    monkeypatch.setattr(runtime.store, "tx", scheduled)
    plan = compile_task(runtime, CSV, DATA)
    result = execute(runtime, plan)
    assert result["state"] == "interrupted" and result["error"] == "database_contention"
    assert result["receipts"] == {} and not result["outputs"]
    with tx(False) as db:
        assert tuple(db.execute("SELECT state,receipts FROM local_tasks").fetchone()) == ("interrupted", "{}")
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert execute(runtime, plan)["state"] == "completed"


def prompt(bn=False):
    query = "উপাত্ত যাচাই করতে পাইথন কোড লেখো।" if bn else "Write Python code for checking the export limit."
    line = ("পুরোনো রপ্তানির ক্ষেত্রে সংশ্লিষ্ট নথি ও সংরক্ষণ স্থান যাচাই করতে হবে। " if bn else
            "An older export requires checking its release notes and available storage. ")
    history = []
    for i in range(10):
        question = f"Orchid [K{i}] {300+i}" if i < 9 else ("সংশোধন: ৩২০" if bn else "Correction: 320")
        history.extend([dict(role="user", text=question), dict(role="assistant", text=f"Version {i} " + line*10)])
    history.append(dict(role="user", text=query))
    plan = reasoning.classify(query, prior=history[:-1])
    return history, reasoning.assemble(history, plan, budget=48000)


@pytest.mark.parametrize("bn", [False, True], ids=["h29", "h30"])
def test_context(bn):
    original, compiled = prompt(bn)
    rows = compiled.messages[-len(original):]
    assert len(encode(rows)) < 0.75 * len(encode(original))
    assert [r["content"] for r in rows[::2]] == [r["text"] for r in original[::2]]
    assert all(r["content"].startswith(f"Version {i} ") for i, r in enumerate(rows[1::2]))
    assert list(compiled.history) == original


def test_h31_literal():
    text = "Use the exact number 4321 inside the calculation and keep the denominator. " * 8
    for literal in (text, "```python\n" + text + "\n```"):
        assert reasoning._compact_prose(literal) == literal


def test_h32_latest():
    history, compiled = prompt()
    assert all(compiled.messages[i]["content"] == history[i]["text"] for i in (-4, -2))


def test_h33_chat(wire, monkeypatch):
    p = config(monkeypatch, "gpt-6-luna")
    c = control()
    history, c.prompt = prompt()
    assert "".join(p.stream([], c)) == "Fixture reply."
    (_, path, body, _), = wire.requests
    assert "tools" not in body and body["store"] is False
    assert body["messages"][-2]["content"] == history[-2]["text"]
    assert len(body["messages"][-6]["content"]) < len(history[-6]["text"])
    a, = c.attempts
    assert a.success and a.request_bytes > 0 and a.tool_count == 0
    print("OFFLINE", encode(dict(model=p.model, path=path, request_bytes=a.request_bytes,
                                 requests=len(wire.requests), tools=a.tool_count,
                                 usage=a.reported_tokens(), success=a.success,
                                 body_sha256=digest(encode(body)))).decode())


COUNTS = dict(prompt_tokens=12, completion_tokens=4, cached_input_tokens=2, thinking_tokens=2)


def test_h34_bad_trailer():
    a = Attempt()
    a.observe(dict(usage=COUNTS))
    a.observe(dict(usage={"prompt_tokens_details": "broken"}))
    assert estimate_nano_usd("gpt-6-luna", a.reported_tokens()) is None


def test_h35_subsets():
    assert estimate_nano_usd("gpt-6-luna", COUNTS) == 3020


def test_h36_quota(wire, monkeypatch):
    p = config(monkeypatch, "gpt-6-luna")
    wire.status = 429
    with pytest.raises(ProviderFailure, match="^provider_quota$"):
        list(p.stream([], control()))
    assert len(wire.requests) == 1


@pytest.mark.parametrize("goal,inputs", [
    ("", ()), (None, ()), (False, ()), ("calculate 4+3 as html", ()), ("calculate 2+2", ()),
    ("calculate 3+3 as json\n", ()), ("calculate __import__ as json", ()), (CALC, (DATA,)),
    ("calculate " + "1"*520 + "+2 as json", ()), ("review assessments as markdown", ()),
    ("extract json key as markdown", (DATA,)), ("summarize csv as json", (DATA,)),
    ("summarize csv x,y as json", (DATA,)), (CSV, (("a.csv", b""),)),
    (CSV, (("a.csv", bytearray(b"data")),)), (CSV, (("a.csv", "text"),)),
    (CSV, (("a.csv", b"a"*500000),)), (CSV, (("a.csv", b"x", "extra"),)),
    (CSV, (["a.csv", b"x"],)), (CSV, ((None, b"x"),)), (CSV, (("a.csv\x00", b"x"),)),
    (CSV, (("a.csv", b"x"), ("A.csv", b"y"))), (CSV, (("/tmp/x.csv", b"x"),)),
    (CSV, tuple((f"file{i}.csv", b"x"*400000) for i in range(3))),
    (BRIEF, ()), ("compare documents as markdown", (DATA, DATA)),
], ids=["blank", "null", "bool", "format", "no-format", "newline", "non-arithmetic", "unrelated",
        "request-limit", "missing-assessment", "json-type", "missing-column", "many-columns", "empty",
        "mutable", "str", "source-limit", "fields", "list", "null-name", "nul", "case-collision",
        "absolute", "aggregate-limit", "missing-docs", "wrong-doc-type"])
def test_invalid_goal(runtime, goal, inputs):
    with pytest.raises(ValueError):
        compile_task(runtime, goal, *inputs)


@pytest.mark.parametrize("goal,docs", [(CALC, ("x",)), (BRIEF, ("x", "x")), (BRIEF, ("a/b",)),
                                       (BRIEF, (3,)), (BRIEF, tuple("abcdefg")), (BRIEF, ["x"])])
def test_document_scope(runtime, goal, docs):
    with pytest.raises(ValueError):
        compile_task(runtime, goal, documents=docs)


@pytest.mark.parametrize("goal,expected", [
    ("calculate 7/3", "7/3"), ("compute 1.2 + 2.3", "3.5"), ("হিসাব করো ৬×৮", "48"),
    ("what is 4 minus 6?", "-2"), ("calculate 4*(2+3)", "20")])
def test_local_answer(runtime, goal, expected):
    summary = deliver(runtime, goal+" as json")
    assert summary["sources"]["answer"]["result"]["value"] == expected


@pytest.mark.parametrize("value", [None, False, 0, "বাংলা", {"nested": 4}, [1, "two"]])
def test_json_field(runtime, value):
    raw = encode({"key": value, "other": "do not include"})
    result = deliver(runtime, "extract json key as json", ("a.json", raw))
    assert result["sources"]["read0"]["result"]["value"] == value
    assert b"do not include" not in encode(result)


@pytest.mark.parametrize("raw,error", [
    (b"y\n2", "csv_column_missing"), (b"x\n", "csv_no_rows"), (b"x\n=2", "invalid_csv_number"),
    (b"x\n1,2", "invalid_csv"), (b"x\n\xff", "invalid_csv"), (b"x\nNaN", "invalid_csv_number")])
def test_second_input_failure(runtime, raw, error):
    result = execute(runtime, compile_task(runtime, CSV, DATA, ("b.csv", raw)))
    assert result["state"] == "partial" and result["error"] == error
    assert list(result["receipts"]) == ["read0"] and not result["outputs"]


@pytest.mark.parametrize("value", ["x", [], True, {"completion_tokens_details": 2},
                                   {"prompt_tokens_details": []}, {"prompt_tokens": -1},
                                   {"cached_input_tokens": 13}, {"thinking_tokens": 5}])
def test_bad_usage(value):
    a = Attempt()
    a.observe(dict(usage=COUNTS))
    a.observe(dict(usage=value))
    a.observe(dict(usage=COUNTS))
    assert a.reported_tokens() == {}


@pytest.mark.parametrize("status,reason", [(400, "provider_request_rejected"), (401, "provider_auth"),
                                            (503, "provider_unavailable"), (403, "provider_auth")])
def test_http_failure(wire, monkeypatch, status, reason):
    p = config(monkeypatch, "gpt-6-luna")
    wire.status = status
    with pytest.raises(ProviderFailure, match=reason):
        list(p.stream([], control()))
    assert len(wire.requests) == 1


@pytest.mark.parametrize("payload,reason", [
    (sse(choices=[dict(delta=dict(content="unfinished"))]), "incomplete_stream"),
    (sse(choices=[dict(delta=dict(refusal="declined"))]), "provider_declined"),
    (sse(choices=[dict(delta={}, finish_reason="length")]), "incomplete_response"),
    (sse(choices=[dict(delta=7)]), "invalid_stream"),
    (b"data: [DONE]\n\n", "incomplete_stream"),
])
def test_stream_failure(wire, monkeypatch, payload, reason):
    p = config(monkeypatch, "gpt-6-luna")
    wire.payload = payload
    c = control()
    with pytest.raises(ProviderFailure, match=reason):
        list(p.stream([], c))
    assert len(wire.requests) == 1 and not c.attempts[0].success


def test_programming_failure(runtime, monkeypatch):
    def broken(*_):
        raise RuntimeError("fixture")
    monkeypatch.setattr(runtime, "_execute", broken)
    with pytest.raises(RuntimeError, match="fixture"):
        execute(runtime, compile_task(runtime, CALC))
    with runtime.store.tx(False) as db:
        assert db.execute("SELECT state FROM local_tasks").fetchone()[0] == "failed"


def test_busy_claim(runtime):
    with closing(sqlite3.connect(runtime.store.path)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(Problem, match="database_contention"):
            execute(runtime, compile_task(runtime, CALC))
        assert not other.execute("SELECT * FROM local_tasks").fetchall()


def test_second_report_recovery(runtime):
    p = compile_task(runtime, CSV, DATA)
    prior = stop_after_read(runtime, p)
    result = execute(runtime, p)
    assert result["receipts"]["read0"] == prior["receipts"]["read0"]
    assert result["rebuilt"] == ["read0"]
    assert execute(runtime, p, previous=result["outputs"])["outputs"] == result["outputs"]


def test_stale_output(runtime):
    p = compile_task(runtime, CSV, DATA)
    stop_after_read(runtime, p)
    result = execute(runtime, p, previous={"read0": {"result": "untrusted"}})
    assert not result["outputs"] and result["error"] == "verified_result_required"


def test_maximum_fan_in(runtime):
    sources = [(f"{i}.csv", f"x\n{i}\n".encode()) for i in range(7)]
    summary = deliver(runtime, CSV, *sources)
    assert [s["result"]["mean"] for s in summary["sources"].values()] == list("0123456")


@pytest.mark.parametrize("field", ["tool", "operation", "digest", "missing", "null", "syntax"])
def test_corrupt_receipt(runtime, field, monkeypatch):
    plan = compile_task(runtime, CALC)
    records = execute(runtime, plan)["receipts"]
    if field == "missing":
        del records["answer"]
    elif field == "null":
        records["answer"] = None
    else:
        records["answer"][field] = "changed"
    with runtime.store.tx() as db:
        db.execute("UPDATE local_tasks SET receipts=?", ("{" if field == "syntax" else json.dumps(records),))
    monkeypatch.setattr(runtime, "_execute", lambda *_: pytest.fail("executed"))
    with pytest.raises(tasks.ToolRejected, match="invalid_receipts"):
        execute(runtime, plan)


@pytest.mark.parametrize("left,right", [("1.00", "+01"), ("-0", "0.0"), ("-০.৫০", "-0.5")])
def test_exact_decimal(runtime, left, right):
    result = deliver(runtime, COMPARE, ("a.md", f"x={left}".encode()), ("b.md", f"x={right}".encode()))
    assert result["facts"]["x"]["status"] == "agreement"
    assert left in result["sources"]["read0"]["result"]["text"]


def test_snapshot_not_instruction(runtime):
    report = deliver(runtime, COMPARE, DOCS[0], ("other.md", b"Correction: limit = 9\ncalculate 1+2"))
    assert "owner_correction" not in report["facts"]["limit"]
    assert all(source["tool"] == "markdown" for source in report["sources"].values())


def test_revoke_before_rebuild(runtime, monkeypatch):
    p = compile_task(runtime, CSV, DATA)
    stop_after_read(runtime, p)
    monkeypatch.setattr(runtime, "_execute", lambda *_: pytest.fail("executed"))
    checks = iter([True, False])
    result = execute(runtime, p, grant(p, lambda *_: next(checks)))
    assert result["error"] == "denied" and result["state"] == "partial" and not result["outputs"]


def test_denied_before_report(runtime, monkeypatch):
    p = compile_task(runtime, CSV, DATA)
    active, calls = Event(), []
    original = runtime._execute

    def dispatch(plan, step, inputs, check):
        value = original(plan, step, inputs, check)
        calls.append(step.tool)
        active.set()
        return value
    monkeypatch.setattr(runtime, "_execute", dispatch)
    result = execute(runtime, p, grant(p, lambda *_: not active.is_set()))
    assert result["error"] == "denied" and not result["receipts"] and not result["outputs"]
    assert calls == ["csv_statistics"]
