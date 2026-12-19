"""APEX I frozen development oracles. Only synthetic local state and scripted HTTPS."""
from base64 import b64encode
from dataclasses import replace
import hashlib
import json

import pytest

from app.conversation.local_tasks import digest, encode
from app.conversation.openai_preflight import inspect_profile
from app.conversation.providers import ProviderFailure
from test_nexus_local_routes import service, post, login
from test_nexus_local_tasks import runner, execute, plan, CALC, HASH
from test_nexus_openai_admission import config, response_wire
from test_nexus_protocol_ii import control
from test_nexus_responses_stream import calculator_frames
from test_openai_provider import wire
from test_orbit_ii_native import tool_result
from test_rag_intelligence import pdf


def body(goal, sources=()):
    return {"plan": dict(project="museum", task="winter", request=goal,
                         sources=[dict(name=n, content=b64encode(raw).decode()) for n, raw in sources])}


REV = "a" * 40
REPO = "orchid/paper"
URL = "https://github.com/" + REPO
META = ("repo.json", encode(dict(private=False, full_name=REPO, html_url=URL,
                                 archived=False, default_branch="main", language="Python")))
CODE = b"print(4)"
BLOB = hashlib.sha1(b"blob 8\0" + CODE, usedforsecurity=False).hexdigest()
FILE = ("file.json", encode(dict(type="file", path="a.py", encoding="base64", size=len(CODE),
                                 html_url=f"{URL}/blob/{REV}/a.py", sha=BLOB, content=b64encode(CODE).decode())))
DOC = "https://developers.openai.com/api/docs/"
CSV = ("one.csv", b"Total\n-2\n7")
NOTE = ("memo.md", b"port: 12")
DATA = ("data.json", b'{"ship":false,"dates":[3,4]}')
REPORT = ("issue.csv", b"title,description,evidence\nCVE-2025-6789,Owner report,Ticket 98")
KEV = ("notice.json", encode(dict(cveID="CVE-2025-6789", requiredAction="Follow vendor guidance.")))
AVG = "Please find the mean of Total in the CSV as JSON."
KEY = "Get the field ship from JSON as JSON"
DOCS = "Compare the documents as JSON"
READ = "Read the document as JSON"
FIX = "Prepare a remediation report as JSON"
GIT = "Review GitHub " + REPO + " as JSON"
ADVISORY = "Review the advisory as JSON"


@pytest.mark.parametrize("goal,sources,expected", [
    (AVG, [CSV], '"mean":"5/2"'),
    ("গড় বের করো ভর জেসন হিসেবে", [("a.csv", "ভর\n৩\n৯".encode())], '"mean":"6"'),
    (AVG, [CSV, ("two.csv", b"Total\n200")], '"mean":"200"'),
    ("Extract JSON dates as JSON", [DATA], '"value":[3,4]'),
    (KEY, [DATA], '"value":false'),
    ("জেসন থেকে নাম জেসন হিসেবে", [("x.json", '{"নাম":"ছবি"}'.encode())], '"value":"ছবি"'),
    (DOCS, [NOTE, ("b.md", b"port: 14")], '"status":"conflict"'),
    (DOCS, [NOTE, ("b.txt", b"interval: 15")], '"status":"incomplete"'),
    ("নথি তুলনা করো জেসন হিসেবে", [NOTE, ("b.md", "port: ১২".encode())], '"status":"agreement"'),
    ("Review security reports as JSON", [REPORT], '"evidence":"Ticket 98"'),
    (ADVISORY, [KEV], '"actions":["Follow vendor guidance."]'),
    (READ, [NOTE], '"text":"port: 12"'),
    ("Extract text from the PDF as JSON", [("x.pdf", pdf())], "# Page 1\\nOrchid retrieval evidence"),
    ("Calculate SHA256 as JSON", [NOTE], '"sha256":"' + digest(NOTE[1]) + '"'),
    ("What is 88 divided by 8 as JSON?", [], '"value":"11"'),
    ("Compare official documentation as JSON", [(DOC+"pricing", b"price: 1"),
                                                (DOC+"guides/function-calling", b"price: 2")], '"comparison"'),
    (GIT, [META], '"default_branch":"main"'),
    (f"Review GitHub {REPO} at {REV} file a.py as JSON", [META, FILE], BLOB),
    (FIX, [REPORT, KEV], '"guidance":[{"actions":["Follow vendor guidance."]'),
    ("Extract JSON dates as Markdown", [DATA], '"dates"'),
], ids=[f"A{i:02}" for i in range(1, 21)])
def test_artifact(service, goal, sources, expected):
    server, provider, req = service()
    cookie = login(req)
    data = body(goal, sources)
    status, preview = post(req, cookie, "preview", data)
    assert status == 200 and preview["provider_requests"] == 0
    steps = preview["steps"]
    assert steps[-1]["needs"] == [s["key"] for s in steps[:-1]]
    assert all(s["sha256"] == digest(raw) for s, (_, raw) in zip(steps, sources))
    status, result = post(req, cookie, "execute", data | dict(approval_id=preview["approval_id"], approve=True))
    assert status == 200 and result["state"] == "completed" and result["result_available"]
    assert len(result["receipts"]) == len(result["outputs"]) == len(steps)
    for key, value in result["outputs"].items():
        assert digest(encode(value)) == result["receipts"][key]["digest"]
    summary = result["outputs"]["summary"]["result"]
    text = summary.get("markdown", encode(summary).decode())
    assert expected in text and all(digest(raw) in text for _, raw in sources)
    assert not provider.calls
    with server.engine.store.tx(False) as db:
        assert not db.execute("SELECT 1 FROM messages").fetchone()
    print("ARTIFACT", encode(dict(goal=goal, steps=steps, result=result)).decode())


@pytest.mark.parametrize("goal,sources,change", [
    ("Summarize CSV as JSON", [CSV], {}),
    ("Extract JSON as JSON", [DATA], {}),
    (READ.replace("JSON", "HTML"), [NOTE], {}),
    (READ + " and send", [NOTE], {}),
    (READ, [("../secret.md", b"abc")], {}),
    (DOCS, [NOTE, ("Memo.md", b"a")], {}),
    (READ, [("a.md", b"")], {}),
    (READ, [], dict(sources=[dict(name="a.md", content="%%%")])),
    (DOCS, [(f"{i}.md", b"x") for i in range(8)], {}),
    (READ, [NOTE], dict(task="../job")),
    (READ, [NOTE], dict(destination="remote")),
    ("Calculate 1+1 as JSON", [NOTE], {}),
    ("Compare project memory and knowledge for rate as JSON", [], {}),
    ("Inspect Python source as JSON", [NOTE], {}),
    ("Compare documentation as JSON", [(DOC+"pricing", b"a"), ("https://example.org", b"b")], {}),
    (DOCS, [NOTE], {}),
    (" " * 513 + READ, [NOTE], {}),
    (READ + "\n", [NOTE], {}),
    ("Run shell as JSON", [], {}),
    (AVG, [CSV, NOTE], {}),
], ids=[f"B{i:02}" for i in range(1, 21)])
def test_no_admission(service, goal, sources, change):
    server, provider, req = service()
    data = body(goal, sources)
    data["plan"].update(change)
    status, error = post(req, login(req), "preview", data)
    assert status == 400 and not provider.calls and not server.engine.local_approvals.pending
    with server.engine.store.tx(False) as db:
        assert not db.execute("SELECT 1 FROM local_tasks").fetchone()


@pytest.mark.parametrize("goal,sources", [
    (KEY, [("x.json", b"{}")]), (KEY, [("x.json", b'{"ship":1,"ship":0}')]),
    (KEY, [("x.json", b"[]")]), (AVG, [("x.csv", b"Total\nunknown")]),
    (READ, [("x.md", b"  ")]), (READ, [("x.pdf", b"bad pdf")]),
    (ADVISORY, [("x.json", b"[]")]), (FIX, [REPORT, ("x.json", b'{"cveID":"CVE-2025-6789"}')]),
    (GIT, [("meta.json", b'{"private":true}')]), (AVG, [CSV, ("q.csv", b"fee\n2")]),
], ids=[f"C{i:02}" for i in range(1, 11)])
def test_no_delivery(tmp_path, goal, sources):
    r = runner(tmp_path)
    out = execute(r, r.plan_request("orchid", "a", goal, sources=tuple(sources)))
    assert out["state"] in {"failed", "partial"} and out["error"]
    assert not out["result_available"] and not out["outputs"] and "summary" not in out["receipts"]


@pytest.mark.parametrize("case", ["session", "field", "format", "expired", "revoked", "refresh", "cancel", "replay"])
def test_scope(service, case, monkeypatch):
    server, provider, req = service()
    cookie = login(req)
    data = body(KEY, [DATA])
    status, preview = post(req, cookie, "preview", data)
    assert status == 200
    auth = dict(approval_id=preview["approval_id"])
    payload = data | auth | dict(approve=True)
    if case == "session":
        cookie = login(req)
    elif case == "field":
        payload["plan"]["request"] = KEY.replace("ship", "dates")
    elif case == "format":
        payload["plan"]["request"] = KEY[:-4] + "Markdown"
    elif case == "expired":
        monkeypatch.setattr("app.conversation.local_tasks.time", lambda: preview["expires"])
    elif case == "revoked":
        assert post(req, cookie, "revoke", auth)[0] == 200
    elif case == "refresh":
        assert post(req, cookie, "preview", data) == (200, preview)
        payload["approve"] = "reuse"
    elif case == "cancel":
        monkeypatch.setattr(server.engine, "draining", True)
    else:
        assert post(req, cookie, "execute", payload)[1]["result_available"]
        payload["approve"] = "reuse"
    monkeypatch.setattr(server.engine.local_tasks, "_execute", lambda *_: pytest.fail("unexpected work"))
    status, result = post(req, cookie, "execute", payload)
    if case in ("cancel", "replay"):
        assert status == 200 and result["result_available"] is False and not result["outputs"]
        assert result["state"] == ("cancelled" if case == "cancel" else "completed")
    else:
        assert status == 403
    assert not provider.calls


@pytest.mark.parametrize("restart", [False, True])
def test_terminal_recovery(tmp_path, restart):
    r = runner(tmp_path)
    p = plan(CALC, replace(HASH, needs=()))

    def stop():
        with r.store.tx(False) as db:
            return bool(db.execute("SELECT 1 FROM local_tasks WHERE receipts!='{}'").fetchone())

    prior = execute(r, p, cancelled=stop)
    assert prior["state"] == "cancelled" and not prior["result_available"]
    if restart:
        r = runner(tmp_path)
    result = execute(r, p)
    assert result["result_available"] and result["rebuilt"] == ["one"]
    assert set(result["outputs"]) == {"one", "two"} and prior["receipts"]["one"] == result["receipts"]["one"]


@pytest.mark.parametrize("endpoint", ["chat/completions", "responses"])
@pytest.mark.parametrize("change", ["id", "output", "arguments", "value", "receipt", "revoked", "budget"])
def test_second_request(monkeypatch, wire, endpoint, change):
    monkeypatch.setenv("SORA_OPENAI_CHAT_ROUNDTRIP", "yes")
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP", "yes")
    provider = config(monkeypatch, "gpt-6-luna", endpoint)
    c = control()
    c.native_calculation, c.native_roundtrip = "1+2", True
    allowed = True
    c.tool_session_allowed = lambda: allowed
    chat = endpoint == "chat/completions"
    wire.payload = tool_result("1+2") if chat else response_wire(calculator_frames())
    assert "Local calculation: 3." in "".join(provider.stream([], c))
    call, output = c.tool_continuation[-2:]
    if change == "id":
        output["tool_call_id" if chat else "call_id"] = "different"
    elif change == "output":
        output["content" if chat else "output"] = "5"
    elif change == "arguments":
        args = call["tool_calls"][0]["function"] if chat else call
        args["arguments"] = "{}"
    elif change == "value":
        c.tool_value = "4"
    elif change == "receipt":
        c.tool_receipt = replace(c.tool_receipt, call_id="another")
    elif change == "revoked":
        allowed = False
    else:
        c.reserve_paid = lambda *_: False
    with pytest.raises(ProviderFailure, match="paid_request_budget" if change == "budget" else "tool_approval_revoked"):
        list(provider.stream([], c))
    assert len(wire.requests) == len(wire.connections) == len(c.attempts) == c.local_tool_count == 1


@pytest.mark.parametrize("setting,value,ready", [
    ("OPENAI_API_KEY", "", False), ("PAID_CONFIRMED", "no", False),
    ("MODEL", "unknown-local-label", False), ("MODEL", "gpt-5-nano", False),
    ("ENDPOINT", "bad", False), ("REQUESTS_PER_DAY", "4", False), ("TURN_NANO_USD", "0", False),
    ("MODEL", "gpt-6.1-terra", False), ("REQUESTS_PER_DAY", "1", False),
    ("ENDPOINT", "chat/completions", True), ("ENDPOINT", "responses", True),
])
def test_readiness(monkeypatch, wire, setting, value, ready):
    config(monkeypatch, "gpt-6-luna")
    monkeypatch.setenv("SORA_OPENAI_CALCULATOR_ROUNDTRIP", "yes")
    monkeypatch.setenv("SORA_OPENAI_CHAT_ROUNDTRIP", "yes")
    monkeypatch.setenv(setting if setting == "OPENAI_API_KEY" else "SORA_OPENAI_" + setting, value)
    report = inspect_profile()
    assert report["ready"] is ready and bool(report["issues"]) is not ready
    assert not wire.connections and not report["probed"]
    assert "synthetic-orbit" not in json.dumps(report) and "unknown-local-label" not in json.dumps(report)
    if ready:
        assert report["confirmations"] == ["calculator"] and report["ordinary_reservation_nano_usd"] > 0


def test_trusted_source(tmp_path):
    r = runner(tmp_path)
    raw = b"import math\nprint(math.pi)\n"
    path = tmp_path / "geometry.py"
    path.write_bytes(raw)
    path.chmod(0o600)
    task = r.plan_source("alpha", "review", "Please inspect the Python source as JSON.",
                         path=path.name, sha256=digest(raw))
    result = execute(r, task)
    assert result["result_available"]
    summary = result["outputs"]["summary"]["result"]["sources"]["source"]["result"]
    assert summary["imports"] == 1 and summary["sha256"] == digest(raw)
    print("TRUSTED", encode(result).decode())


def test_project_conflicts(tmp_path):
    from test_cortex import project
    r = runner(tmp_path)
    ids = project(r)
    doc = r.knowledge.ingest_upload("more.py", b"limit: 450", approve=True)
    r.knowledge.bind_source(doc, dict(project="alpha", edition="v2", path="more.py"), None, approve=True)
    task = r.plan_request("alpha", "memo", "Compare project memory and knowledge for limit as JSON",
                          documents=(*ids, doc))
    result = execute(r, task)
    assert result["result_available"]
    fact = result["outputs"]["summary"]["result"]["facts"]["limit"]
    assert set(fact["values"]) == {"450", "600", "320"} and fact["owner_correction"] == "320"
    assert fact["status"] == "conflict"
    print("TRUSTED", encode(result).decode())


@pytest.mark.parametrize("missing", [None, {}, []])
def test_missing_read(tmp_path, monkeypatch, missing):
    r = runner(tmp_path)
    monkeypatch.setattr(r, "_execute", lambda *_: missing)
    out = execute(r, r.plan_request("a", "b", READ, sources=(NOTE,)))
    assert out["error"] == "verified_result_required" and not out["receipts"] and not out["result_available"]


def test_bad_profile(monkeypatch):
    config(monkeypatch, "gpt-6-luna")
    monkeypatch.setenv("SORA_MODEL_PROFILES", '[{"output_tokens":false}]')
    assert not inspect_profile()["ready"]


def test_accounting_packet():
    from app.conversation.instructions import wire_messages
    rows = [{"citation": "K1", "body": "  Fee: 42,  new."}, {"citation": "K2", "body": "Fee: 34"}]
    data = json.dumps(rows)
    messages = wire_messages([{"role": "user", "text": data}], knowledge=data)
    packet = messages[1]["content"].split("\n", 1)[1]
    assert len(packet) < len(data) and json.loads(packet) == rows and messages[2]["content"] == data


@pytest.mark.parametrize("reason,expected", [("BUSY", "database_contention"), ("LOCKED", "database_contention"),
                                             ("IOERR", "storage_error")])
def test_storage_diagnosis(service, monkeypatch, reason, expected):
    import sqlite3
    from uuid import uuid4

    server, provider, req = service()
    store = server.engine.store
    cid = store.create()["id"]
    cookie = login(req)

    def fail(*args, **kwargs):
        exc = sqlite3.OperationalError("private database detail")
        exc.sqlite_errorcode = getattr(sqlite3, "SQLITE_" + reason)
        raise exc

    monkeypatch.setattr(store, "context", fail)
    status, _, raw = req("POST", f"conversations/{cid}/messages",
                         dict(text="Draft a short reply", request_id=str(uuid4()),
                              approved_context=True, approved_provider=provider.name), cookie)
    assert status == 202
    mid = json.loads(raw)["id"]
    stream = req("GET", f"messages/{mid}/events", cookie=cookie)[2]
    row = store.message(mid)
    assert row["state"] == "failed" and row["error"] == expected
    assert b"private database detail" not in stream and not provider.calls
