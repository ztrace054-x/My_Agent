"""VANGUARD independent application holdouts: synthetic state and inputs only."""
from fractions import Fraction

import pytest

from app.conversation.local_tasks import digest, encode
from app.conversation.openai_preflight import inspect_profile
from test_apex import body
from test_nexus_local_routes import service, post, login
from test_nexus_openai_admission import config
from test_openai_provider import wire

NOTES = [("first.md", b"quota: 19"), ("second.txt", b"quota: 23"), ("third.md", b"quota: 29")]
TASK = "Extract field Region from the JSON as JSON"
DATA = [("entry.json", b'{"Region":"islands","rate":17}')]
CSV = [("usage.csv", "হার\n-৩\n০\n৬".encode())]

def approve(req,cookie,data):
    status,p=post(req,cookie,"preview",data)
    assert status==200 and p["destination"]=="local" and p["provider_requests"]==0
    return data | dict(approval_id=p["approval_id"], approve=True)

@pytest.mark.parametrize("goal,sources,code",[
    ("Compare the two documents as JSON", NOTES, "unexpected_sources"),
    ("Compare the TWO documents as Markdown", NOTES, "unexpected_sources"),
    ("Compare two documents in a JSON report.", NOTES, "unexpected_sources"),
    ("Compare the two documents as JSON", NOTES[:1], "missing_sources"),
    ("Compare documents as JSON", [], "missing_sources"),
    ("Compare documents as JSON", [NOTES[0],("First.md",b"x")], "invalid_source"),
    ("Calculate SHA256 as JSON", [("note.py",b"x")], "invalid_source"),
    ("Read the PDF as JSON", NOTES[:1], "invalid_source"),
    ("Compare documents as PDF", NOTES, "unsupported_deliverable"),
    ("নথি তুলনা করো জেসন হিসেবে", NOTES[:1], "missing_sources"),
    ("Email the report as Markdown", NOTES, "unsupported_deliverable"),
    ("Extract field Region from the JSON as JSON", [], "missing_sources"),
    ("Compare documents as JSON", [("notes/file.txt",b"x"),NOTES[1]], "invalid_source"),
])
def test_ambiguous_or_overscoped(service,goal,sources,code):
    server,provider,req=service()
    status,result=post(req,login(req),"preview",body(goal,sources))
    assert status==400 and result["error"]==code
    with server.engine.store.tx(False) as db:
        assert db.execute("SELECT count(*) FROM local_tasks").fetchone()[0]==0
    assert not provider.calls

@pytest.mark.parametrize("goal,sources,check",[
    ("Compare the two documents as JSON", NOTES[:2], "conflict-two"),
    ("Compare documents as JSON", NOTES, "conflict-three"),
    ("নথি তুলনা করো জেসন হিসেবে", NOTES[:2], "conflict-two"),
    ("গড় বের করো হার জেসন হিসেবে", CSV, "mean"),
    ("Please hash the files as JSON", NOTES, "hash"),
    (TASK,DATA,"field"),
    ("Read the documents as JSON",[("note.txt",b"Review pointer only")],"text"),
    ("Calculate 41+71 as JSON",[],"sum"),
])
def test_artifact_delivery(service,goal,sources,check):
    _,provider,req=service(); cookie=login(req)
    data=approve(req,cookie,body(goal,sources))
    status,run=post(req,cookie,"execute",data)
    assert status==200 and run["state"]=="completed" and run["result_available"]
    outputs=run["outputs"]
    for name,output in outputs.items():
        assert digest(encode(output))==run["receipts"][name]["digest"]
    r=outputs["summary"]["result"]; found=r["sources"]
    if check.startswith("conflict"):
        quota=r["facts"]["quota"]
        assert quota["status"]=="conflict" and set(quota["values"])==({"19","23","29"} if check.endswith("three") else {"19","23"})
        assert quota["values"]["19"]==[["read0",digest(sources[0][1])]]
    elif check=="mean":
        assert Fraction(found["read0"]["result"]["mean"])==1
    elif check=="hash":
        assert all(found[f"read{i}"]["result"]["sha256"]==digest(s[1]) for i,s in enumerate(sources))
    elif check=="field":
        assert found["read0"]["result"]["value"]=="islands"
    elif check=="text":
        assert found["read0"]["result"]["text"]=="Review pointer only"
    elif check=="sum":
        assert found["answer"]["result"]["value"]=="112"
    status,replayed=post(req,cookie,"execute",data|{"approve":"reuse"})
    assert status==200 and replayed["state"]=="completed" and replayed["result_available"] is False and not replayed["outputs"]
    assert not provider.calls

@pytest.mark.parametrize("change",["project","task","source","second-session","expiration","revoke","reuse-before-approve","cancelled"])
def test_approval_edge(service,monkeypatch,change):
    server,provider,req=service(); cookie=login(req)
    data=approve(req,cookie,body(TASK,DATA))
    if change in ("project","task"):
        data["plan"][change]="other"
    elif change=="source":
        data["plan"]["sources"]=body(TASK,[("entry.json",b'{"Region":"uplands"}')])["plan"]["sources"]
    elif change=="second-session":
        cookie=login(req)
    elif change=="expiration":
        _,p=post(req,cookie,"preview",{"plan":data["plan"]})
        monkeypatch.setattr("app.conversation.local_tasks.time",lambda:p["expires"])
    elif change=="revoke":
        assert post(req,cookie,"revoke",{"approval_id":data["approval_id"]})[0]==200
    elif change=="reuse-before-approve":
        data["approve"]="reuse"
    else:
        server.engine.draining=True
    status,result=post(req,cookie,"execute",data)
    if change=="cancelled":
        assert status==200 and result["state"]=="cancelled" and not result["result_available"]
    else:
        assert status==403 and result["error"]=="task_denied"
    assert not provider.calls

@pytest.mark.parametrize("setting,value",[
 ("TURN_NANO_USD","0"),("REQUESTS_PER_MONTH","0"),("CALCULATOR_TOOL","auto"),("ENDPOINT","unlisted"),
])
def test_profile_rejects_unusable_settings(monkeypatch,wire,setting,value):
    config(monkeypatch,"gpt-6-luna")
    monkeypatch.setenv("SORA_OPENAI_"+setting,value)
    r=inspect_profile()
    assert r["ready"] is False and r["issues"] and not r["probed"] and not wire.connections
    assert "synthetic-orbit" not in encode(r).decode()


@pytest.mark.parametrize("reason", ["malformed-json", "missing-field", "empty-document"])
def test_failed_input_does_not_deliver(service,reason):
    _,provider,req=service(); cookie=login(req)
    if reason=="empty-document":
        data=body("Compare documents as JSON",[("one.md",b"   "),NOTES[1]])
    else:
        raw=b'{"Region":' if reason=="malformed-json" else b'{"Other":7}'
        data=body(TASK,[("attempt.json",raw)])
    status,run=post(req,cookie,"execute",approve(req,cookie,data))
    assert status==200 and run["state"]=="failed" and not run["result_available"]
    assert "summary" not in run["receipts"] and not run["outputs"] and not provider.calls


def test_paid_ledger_calendar_and_boundary(tmp_path):
    from app.conversation.store import Store
    path=tmp_path/"ledger.sqlite"
    s=Store(path)
    assert s.reserve_paid_request("OpenAI",(1,2),day="2026-12-29")
    assert not s.reserve_paid_request("OpenAI",(1,2),day="2026-12-29")
    assert s.reserve_paid_request("OpenAI",(1,2),day="2026-12-30")
    s=Store(path)
    assert not s.reserve_paid_request("OpenAI",(1,2),day="2026-12-31")
    assert not s.reserve_paid_request("OpenAI",(1,2),day="2026-12-28")
    assert s.reserve_paid_request("OpenAI",(1,2),day="2027-01-01")


@pytest.mark.parametrize("project", ["admitted","other"])
def test_document_scope_on_bengali_comparison(tmp_path,project):
    from test_nexus_local_tasks import runner, execute
    r=runner(tmp_path)
    note=r.knowledge.ingest_upload("matrix.py","সীমা: ১৬".encode(),approve=True)
    r.knowledge.bind_source(note,dict(project="admitted",edition="r1",path="matrix.py"),None,approve=True)
    r.memory.save("decision",project,"quota","সংশোধন: সীমা = ১২",confirmed=True)
    request=r.plan_request(project,"review","স্মৃতি ও নথি তুলনা সীমা জেসন হিসেবে",documents=(note,))
    out=execute(r,request)
    if project=="other":
        assert out["error"]=="denied" and not out["result_available"] and not out["outputs"]
    else:
        fact=out["outputs"]["summary"]["result"]["facts"]["সীমা"]
        assert out["result_available"] and fact["status"]=="conflict" and fact["owner_correction"]=="12"


def test_interrupted_comparison_recovers_authentic_terminal_receipt(tmp_path):
    from test_nexus_local_tasks import runner, execute
    r=runner(tmp_path)
    p=r.plan_request("p","recovery","Compare two documents as JSON",sources=tuple(NOTES[:2]))
    def after_first():
        with r.store.tx(False) as db:
            return bool(db.execute("SELECT 1 FROM local_tasks WHERE receipts!='{}'").fetchone())
    first=execute(r,p,cancelled=after_first)
    assert first["state"]=="cancelled" and not first["result_available"] and set(first["receipts"])=={"read0"}
    resumed=execute(runner(tmp_path),p)
    assert resumed["result_available"] and resumed["receipts"]["read0"]==first["receipts"]["read0"]
    assert resumed["outputs"]["summary"]["result"]["facts"]["quota"]["status"]=="conflict"
