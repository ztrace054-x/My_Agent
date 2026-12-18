"""Synthetic execution receipts for the private local application API."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
import time

import pytest

from app.conversation.knowledge import Knowledge
from app.conversation.local_tasks import Grant, LocalTasks, Plan, Step, digest, encode
from app.conversation.memory import Memory
from app.conversation.nexus_tools import ToolRejected
from app.conversation.store import Store


def runner(root):
    store = Store(root / "test.db")
    return LocalTasks(store, Memory(store.tx), Knowledge(store.tx), workspace=root)


def plan(*steps, task="example"):
    return Plan("saad", "alpha", task, steps)


def grant(p, current=lambda *_: True):
    return Grant(p.fingerprint(), "test", int(time.time()) + 120, current)


def execute(runtime, p, approval=None, session="test", cancelled=lambda: False, previous=None):
    return runtime.run(p, approval or grant(p), session, cancelled=cancelled, previous=previous)


CALC = Step("one", "calculate", "input", "1+2")
HASH = Step("two", "sha256", "a.txt", raw=b"abc", needs=("one",))


@pytest.mark.parametrize("change", [
    "owner", "session", "task", "project", "resource", "tool", "destination",
    "provider", "model", "disclosure", "cost", "effect", "expiry", "argument",
])
def test_scope_bound(tmp_path, change):
    runtime = runner(tmp_path)
    original = p = plan(CALC)
    approval = grant(original)
    if change == "expiry":
        approval = replace(approval, expires=1)
    elif change in {"resource", "tool", "argument"}:
        p = plan(replace(CALC, **{"argument": {"parameter": "2+2"}, "resource": {"resource": "b"},
                                  "tool": {"tool": "memory", "resource": "alpha"}}[change]))
    elif change != "session":
        p = replace(p, **{change: 1 if change == "cost" else "different"})
    with pytest.raises((PermissionError, ValueError)):
        execute(runtime, p, approval, "other" if change == "session" else "test")
    with runtime.store.tx(False) as db:
        assert not db.execute("SELECT * FROM local_tasks").fetchall()


@pytest.mark.parametrize("steps", [(CALC, CALC), (HASH, CALC), (), tuple(
    replace(CALC, key=str(i)) for i in range(9)), (replace(CALC, needs=("one",)),),
    (replace(CALC, tool="unknown"),), (replace(CALC, raw=b"extra"),)])
def test_bad_plan(tmp_path, steps):
    with pytest.raises(ValueError):
        execute(runner(tmp_path), plan(*steps))


def test_concurrent_claim_and_revocation(tmp_path, monkeypatch):
    runtime = runner(tmp_path)
    p = plan(CALC)
    entered, release, revoked = Event(), Event(), Event()
    original = runtime._execute
    calls = []

    def stop(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(runtime, "_execute", stop)
    monkeypatch.setattr("app.conversation.nexus_tools.compute", calls.append)
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(execute, runtime, p, grant(p, lambda *_: not revoked.is_set()))
        assert entered.wait(5)
        with pytest.raises(ToolRejected, match="task_conflict"):
            execute(runtime, p)
        revoked.set()
        release.set()
        assert worker.result()["error"] == "denied"
    assert not calls


def test_resume_and_conflict(tmp_path):
    runtime = runner(tmp_path)
    p = plan(CALC, HASH)
    def stopped():
        with runtime.store.tx(False) as db:
            return bool(db.execute("SELECT 1 FROM local_tasks WHERE receipts!='{}'").fetchone())
    assert execute(runtime, p, cancelled=lambda: True)["state"] == "cancelled"
    partial = execute(runtime, p, cancelled=stopped)
    assert partial["state"] == "cancelled" and list(partial["receipts"]) == ["one"]
    resumed = execute(runtime, p)
    assert resumed["state"] == "completed" and resumed["reused"] == ["one"]
    assert resumed["outputs"]["two"]["result"] == {"bytes": 3, "sha256": hashlib.sha256(b"abc").hexdigest()}
    with pytest.raises(ToolRejected, match="task_conflict"):
        execute(runtime, plan(CALC))


def test_receipt_integrity(tmp_path):
    r = runner(tmp_path)
    p = plan(CALC)
    approval = grant(p)
    first = execute(r, p, approval)
    again = execute(r, p, approval, previous=first["outputs"])
    assert again["reused"] == ["one"] and again["outputs"] == first["outputs"]
    first["outputs"]["one"]["result"]["value"] = "4"
    assert execute(r, p, previous=first["outputs"])["error"] == "verified_result_required"


def workflow(letter, result):
    assert result["state"] == "completed", result
    print("WORKFLOW", letter, encode(result).decode())
    return {k: v["result"] for k, v in result["outputs"].items()}


def test_source(tmp_path):
    runtime = runner(tmp_path)
    raw = b"import math\nassert math.pi > 3\n"
    path = tmp_path / "main.py"
    path.write_bytes(raw)
    path.chmod(0o600)
    source = Step("code", "inspect-source", "main.py", digest(raw))
    out = workflow("A", execute(runtime, plan(source)))
    assert out["code"]["imports"] == 1 and "2 lines" in out["code"]["summary"]
    path.write_bytes(b"changed")
    assert execute(runtime, plan(source, task="changed"))["state"] == "failed"


def test_github(tmp_path):
    repo = "test/example"
    url = "https://github.com/" + repo
    rev = "a" * 40
    meta = dict(private=False, archived=False, full_name=repo, html_url=url, default_branch="main", language="Python")
    raw = b"print(1)"
    blob = hashlib.sha1(b"blob 8\0" + raw, usedforsecurity=False).hexdigest()
    data = dict(type="file", path="main.py", html_url=f"{url}/blob/{rev}/main.py", encoding="base64",
                size=8, content=base64.b64encode(raw).decode(), sha=blob)
    a = Step("meta", "github-repo", repo, raw=encode(meta))
    b = Step("source", "github-source", repo, rev + ":main.py", encode(data), ("meta",))
    runtime = runner(tmp_path)
    out = workflow("B", execute(runtime, plan(a, b)))
    assert rev in out["source"]["citation"] and out["source"]["record"]["blob"] == blob
    moved = replace(b, raw=encode(dict(data, html_url=data["html_url"].replace(rev, "b"*40))))
    assert execute(runtime, plan(a, moved, task="moved"))["state"] == "partial"


def test_stats(tmp_path):
    runtime = runner(tmp_path)
    raw = 'পরিমাণ,নাম\n২,"ক, খ"\n৪,গ\n৬,ঘ\n'.encode()
    step = Step("csv", "csv_statistics", "numbers.csv", "পরিমাণ", raw)
    out = workflow("C", execute(runtime, plan(step, Step("summary", "report", "local", "markdown",
                                                        needs=("csv",)))))
    assert digest(raw) in out["summary"]["markdown"] and out["csv"]["mean"] == "4"
    bad = 'পরিমাণ,পরিমাণ\n২,"ক, খ"\n৪\n'.encode()
    assert execute(runtime, plan(replace(step, raw=bad), task="bad"))["error"] == "invalid_csv"
    out = workflow("G", execute(runtime, plan(step, replace(HASH, raw=raw, needs=("csv",)), task="pair")))
    assert out["two"]["sha256"] == out["csv"]["source_sha256"]


def test_assessment(tmp_path):
    raw = b"title,description,evidence\nObservation,Owner report,Fixture\n"
    a = Step("first", "assessment", "a.csv", raw=raw)
    b = replace(a, key="second", resource="b.csv", raw=raw.replace(b"\n", b"\r\n"))
    out = workflow("D", execute(runner(tmp_path), plan(a, b, Step(
        "summary", "report", "local", "json", needs=("first", "second")))))
    finding, = out["summary"]["findings"]
    assert finding["sources"] == [digest(a.raw), digest(b.raw)] and finding["verification"] == "unverified"


def test_project(tmp_path):
    r = runner(tmp_path)
    ids = []
    for project, limit in (("alpha", 512), ("beta", 999)):
        doc = r.knowledge.ingest_upload("limit.py", f"limit = {limit}  # সীমা".encode(), approve=True)
        r.knowledge.bind_source(doc, dict(project=project, edition="v1", path="limit.py"), None, approve=True)
        ids.append(doc)
    r.memory.save("decision", "alpha", "limit", "সংশোধন সীমা 320", confirmed=True)
    kb = Step("kb", "knowledge", ids[0], "সীমা limit")
    mem = Step("owner", "memory", "alpha", "সীমা")
    out = workflow("E", execute(r, plan(mem, kb, Step("summary", "report", "local", "json", needs=("owner", "kb")))))
    wire = encode(out["summary"])
    assert b"512" in wire and b"320" in wire and b"limit = 999" not in wire
    assert execute(r, plan(replace(kb, resource=ids[1]), task="other"))["error"] == "denied"


def test_docs(tmp_path):
    base = "https://developers.openai.com/api/docs/models/"
    one = Step("luna", "documentation", base+"gpt-6-luna", raw=b"Chat function calling requires effort none.")
    two = Step("terra", "documentation", base+"gpt-6.1-terra", raw=b"Tools require Responses.")
    out = workflow("F", execute(runner(tmp_path), plan(one, two, Step(
        "summary", "report", "local", "json", needs=("luna", "terra")))))
    assert {v["resource"] for v in out["summary"]["sources"].values()} == {one.resource, two.resource}


def test_restart(tmp_path):
    child = """
import os, sys
from test_nexus_local_tasks import runner, plan, CALC, HASH, execute, Path
r = runner(Path(sys.argv[1]))
original = r._execute
def interrupt(p, step, inputs, check):
    if step == HASH:
        os._exit(17)
    return original(p, step, inputs, check)
r._execute = interrupt
execute(r, plan(CALC, HASH))
"""
    proc = subprocess.run([sys.executable, "-c", child, str(tmp_path)], timeout=15,
                          env=dict(os.environ, PYTHONPATH=os.pathsep.join([os.getcwd(), "tests"])))
    assert proc.returncode == 17
    r = runner(tmp_path)
    with r.store.tx(False) as db:
        assert db.execute("SELECT state FROM local_tasks").fetchone()[0] == "interrupted"
    p = plan(CALC, HASH)
    with pytest.raises(PermissionError):
        execute(r, p, grant(p, lambda *_: False))
    result = execute(r, p)
    workflow("H", result)
    assert result["reused"] == ["one"] and list(result["outputs"]) == ["two"]


@pytest.mark.parametrize("raw,ok", [(b'{"x":1,"other":2}', True), (b'{"x":1,"x":2}', False),
                                     (b'{"x":NaN}', False), (b'{"y":1}', False)])
def test_json(tmp_path, raw, ok):
    result = execute(runner(tmp_path), plan(Step("field", "json", "test.json", "x", raw)))
    assert (result["state"] == "completed") is ok
    if ok:
        assert result["outputs"]["field"]["result"] == {"field": "x", "value": 1}


def test_workspace_digest(tmp_path):
    raw = b"local only"
    path = tmp_path / "sample.txt"
    path.write_bytes(raw)
    path.chmod(0o600)
    result = execute(runner(tmp_path), plan(Step("file", "file-sha256", path.name, digest(raw))))
    assert result["outputs"]["file"]["result"] == {"bytes": len(raw), "sha256": digest(raw)}
    assert raw not in encode(result)


def test_advisory_and_document(tmp_path):
    raw = encode({"cveID": "CVE-2025-12345", "requiredAction": "Review the vendor guidance."})
    p = plan(Step("kev", "kev", "supplied.json", raw=raw),
             Step("notes", "markdown", "note.md", raw=b"# Review\r\n"))
    values = execute(runner(tmp_path), p)["outputs"]
    assert values["kev"]["result"]["applicability"] == "unknown"
    assert values["notes"]["result"]["text"] == "# Review\n"


def test_crash_after_execution_never_auto_replays(tmp_path, monkeypatch):
    # Crash after the pure operation returns, before receipt publication.
    child = """
from test_nexus_local_tasks import runner, plan, CALC, execute, Path, sys, os
r = runner(Path(sys.argv[1]))
original = r._execute
def interrupt(*args):
    assert original(*args) == {"value": "3"}
    os._exit(19)
r._execute = interrupt
execute(r, plan(CALC))
"""
    proc = subprocess.run([sys.executable, "-c", child, str(tmp_path)], timeout=15,
                          env=dict(os.environ, PYTHONPATH=os.pathsep.join([os.getcwd(), "tests"])))
    assert proc.returncode == 19
    monkeypatch.setattr(LocalTasks, "_execute", lambda *args: pytest.fail("unexpected replay"))
    p = plan(CALC)
    for _ in range(2):
        r = runner(tmp_path)
        with r.store.tx(False) as db:
            assert tuple(db.execute("SELECT state,receipts FROM local_tasks").fetchone()) == ("interrupted", "{}")
        with pytest.raises(PermissionError):
            execute(r, p, grant(p, lambda *_: False))
        with pytest.raises(ValueError, match="invalid_plan"):
            execute(r, replace(p, effect="write"))
