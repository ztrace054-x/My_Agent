"""SENTINEL independent synthetic acceptance, no provider or installed data."""
import pytest
from test_nexus_local_tasks import runner, execute, grant
from app.conversation.local_tasks import digest, encode

@pytest.mark.parametrize("operation,sources,field,state,code",[
 ("extract json verdict as json",(("north.json",b'{"verdict":false}'),),"verdict","completed",None),
 ("extract json verdict as json",(("north.json",b'{"verdict":null}'),),"verdict","completed",None),
 ("extract json verdict as json",(("north.json",b'["verdict"]'),),"verdict","failed","invalid_result"),
 ("জেসন থেকে মেয়াদ as json",(("east.json",'{"মেয়াদ":0}'.encode()),),"মেয়াদ","completed",None),
 ("summarize csv duration as markdown",(("jan.csv",b'duration\n-5\n5'),),"duration","completed",None),
 ("summarize csv duration as json",(("jan.csv",b'duration\n2'),("feb.csv",b'delay\n3')),"duration","partial","csv_column_missing"),
 ("সিএসভি সারাংশ দিন as json",(("jan.csv",'দিন\n1\n3'.encode()),),"দিন","completed",None),
 ("compare documents as json",(("north.md",b'  '),("south.md",b'delay: 7')),"delay","failed","missing_evidence"),
 ("নথি তুলনা as json",(("north.md",'সময়: ৮.০'.encode()),("south.md",'সময়: ৮'.encode())),"সময়","completed",None),
 ("compare documents as json",(("north.md",b'latency: -0.0'),("south.md",b'latency: 0')),"latency","completed",None),
 ("compare documents as json",(("north.md",b'latency: 4'),("south.md",b'delay: 4')),"latency","completed",None),
 ("compare documents as json",(("north.md",b'latency: 4'),("south.md",b'latency: 5'),("east.md",b'delay: 5')),"latency","completed",None),
],ids=["false-is-data","null-is-data","root-array","bn-json-zero","signed-mean","second-csv-missing-column","bn-csv","empty-evidence","bn-equivalence","signed-zero","missing-source","conflict-and-missing"])
def test_delivery(tmp_path,operation,sources,field,state,code):
    r=runner(tmp_path); p=r.plan_request("alpha","sentinel",operation,sources=sources)
    out=execute(r,p)
    assert out["state"]==state and out["error"]==code
    if code:
        assert not out["outputs"] and "summary" not in out["receipts"]
        return
    for k,v in out["outputs"].items():
        assert digest(encode(v))==out["receipts"][k]["digest"]
    s=out["outputs"]["summary"]["result"]
    if "compare" in operation or operation.startswith("নথি"):
        f=s["facts"][field]
        assert f["status"]==("conflict" if len(sources)==3 else "incomplete" if b"delay" in sources[-1][1] else "agreement")
        assert f["missing"]==(["read2"] if len(sources)==3 else ["read1"] if b"delay" in sources[-1][1] else [])
    elif "json" in operation.split(" as ")[0] or operation.startswith("জেসন"):
        value = s["sources"]["read0"]["result"]["value"]
        if field == "verdict":
            assert value is (False if b"false" in sources[0][1] else None)
        else:
            assert type(value) is int and value == 0
    elif operation.endswith("markdown"):
        assert "    " in s["markdown"]
    else:
        assert s["sources"]["read0"]["result"]["mean"]=="2"

@pytest.mark.parametrize("goal,sources,documents,reason",[
 ("compare documents as html",(),(),"unsupported_deliverable"),
 ("compare documents as json",(("x.md",b"x"),),(),"missing_sources"),
 ("compare documents as json",(("A.md",b"x"),("a.md",b"y")),(),"invalid_source"),
 ("compare documents as json",(("sub/a.md",b"x"),("b.md",b"y")),(),"invalid_source"),
 ("নথি তুলনা as json",(("a.csv",b"x"),("b.md",b"y")),(),"invalid_source"),
 ("compare memory and knowledge rate as json",(),("same","same"),"invalid_documents"),
 ("compare memory and knowledge rate as json",(("a.md",b"x"),),("some",),"invalid_documents"),
 ("extract json rate as json",(("a.json",b"{}"),),("some",),"unexpected_documents"),
 ("calculate 5+5 as json",(("a.json",b"{}"),),(),"unexpected_sources"),
 ("send file as json",(),(),"unsupported_deliverable"),
 ("compare documents\n as json",(),(),"invalid_arguments"),
 ("summarize csv duration as json",tuple((f"{i}.csv",b"duration\n1") for i in range(8)),(),"invalid_arguments"),
])
def test_plan_fail_closed(tmp_path,goal,sources,documents,reason):
    r=runner(tmp_path)
    with pytest.raises(ValueError,match=reason):
        r.plan_request("alpha","sentinel",goal,sources=sources,documents=documents)
    with r.store.tx(False) as db:
        assert not db.execute("SELECT 1 FROM local_tasks").fetchone()

@pytest.mark.parametrize("mutation",["summary","source","unknown","empty","source-only","revoked","cancelled","project"])
def test_replay_truthfulness(tmp_path,mutation):
    r=runner(tmp_path)
    p=r.plan_request("alpha","sentinel","compare documents as json",sources=(("a.md",b"switch: 5"),("b.md",b"switch: 6")))
    first=execute(r,p); previous=first["outputs"]
    if mutation=="summary":
        previous["summary"]={"result":"changed"}
    elif mutation=="source":
        previous["read0"]["source"]="forged"
    elif mutation=="unknown":
        previous["unknown"]={}
    elif mutation=="empty":
        previous={}
    elif mutation=="source-only":
        previous.pop("summary")
    if mutation=="revoked":
        with pytest.raises(PermissionError):
            execute(r,p,grant(p,lambda *_:False),previous=previous)
    elif mutation=="cancelled":
        assert execute(r,p,previous=previous,cancelled=lambda:True)["state"]=="cancelled"
    elif mutation=="project":
        from dataclasses import replace
        with pytest.raises(PermissionError):
            execute(r,replace(p,project="beta"),grant(p),previous=previous)
    else:
        out=execute(r,p,previous=previous)
        if mutation in {"empty","source-only"}:
            assert out["state"]!="completed" or out.get("result_available") is False
        else:
            assert out["state"]=="failed" and out["error"]=="verified_result_required"

def test_complete_terminal_replay_does_not_execute(tmp_path, monkeypatch):
    r = runner(tmp_path)
    p = r.plan_request("alpha", "sentinel", "extract json port as json",
                       sources=(("service.json", b'{"port":42}'),))
    original = execute(r, p)
    expected = original["outputs"]["summary"]

    def unexpected(*args):
        pytest.fail("Completed replay executed another step")

    monkeypatch.setattr(r, "_execute", unexpected)
    replay = execute(r, p, previous={"summary": expected})
    assert replay["state"] == "completed" and replay["result_available"] is True
    assert replay["outputs"] == {"summary": expected}
    assert replay["receipts"] == original["receipts"]
