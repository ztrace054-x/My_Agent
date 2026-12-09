import http.client
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app.conversation.providers import ChatCompletions, Config, configured_provider
from app.conversation.server import make_server
from app.conversation.auth import auth_path, initialize
from app.conversation.engine import ToolPolicy

class Fixture:
    name="DEMO / MOCK"
    model="fixture"
    demo=True
    configured=True
    timeout=1
    def stream(self,history,control):
        self.history=history
        yield "Synthetic "
        if history[-1]["text"]=="fail":
            raise ValueError("fake-private-credential")
        if history[-1]["text"]=="wait":
            control.event.wait(3)
            control.check()
        time.sleep(.14)
        yield "reply"

class ConversationAPI(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"memory.sqlite3"
        initialize(auth_path(self.path), "synthetic fixture passphrase")
        self.start(Fixture())
        self.cid=self.req("POST","conversations",{})[1]["id"]

    def start(self,provider):
        self.server=make_server(self.path,provider,0)
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={"poll_interval":.02})
        self.thread.start()
        self.cookie = ""
        status, _ = self.req("POST", "auth/login", {"password": "synthetic fixture passphrase"})
        self.assertEqual(status, 200)

    def stop(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.server.db_lock.close()

    def tearDown(self):
        self.stop()
        self.temp.cleanup()

    def req(self,method,path,body=None,headers=None):
        c=http.client.HTTPConnection(*self.server.server_address,timeout=4)
        try:
            c.request(method,"/api/v1/"+path,None if body is None else json.dumps(body),
                      {"Content-Type":"application/json","X-MY-Agent":"1",
                       "Origin":f"http://127.0.0.1:{self.server.server_port}",
                       "Cookie":self.cookie} if headers is None else headers)
            res=c.getresponse()
            if cookie := res.getheader("Set-Cookie"):
                self.cookie = cookie.split(";", 1)[0]
            data=res.read()
            if res.getheader("Content-Type")=="text/event-stream":
                return res.status,[json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: ")]
            return res.status,json.loads(data)
        finally:
            c.close()

    def submit(self,text,key=None):
        return self.req("POST","conversations/"+self.cid+"/messages",dict(text=text,request_id=key or str(uuid.uuid4())))

    def events(self,mid):
        return self.req("GET","messages/"+mid+"/events")[1]

    def test_management_persists_and_removes_related_records(self):
        other=self.req("POST","conversations",{})[1]["id"]
        mid=self.submit("keep track")[1]["id"]
        self.events(mid)
        self.assertEqual(self.req("POST",f"conversations/{self.cid}/rename",{"title":" Research "})[1]["title"],"Research")
        self.stop();self.start(Fixture())
        self.assertEqual(self.req("GET",f"conversations/{self.cid}")[1]["title"],"Research")
        rows=self.req("GET","conversations")[1]
        self.assertEqual(rows[0]["id"],self.cid)
        self.assertIn("updated",rows[0])
        self.assertEqual(self.req("POST",f"conversations/{self.cid}/delete",{}),(200,{"deleted":self.cid}))
        self.stop();self.start(Fixture())
        self.assertEqual(self.req("GET",f"conversations/{self.cid}")[0],404)
        self.assertEqual(self.req("GET",f"conversations/{other}")[0],200)
        with self.server.engine.store.tx(False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE chat=?",(self.cid,)).fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE message=?",(mid,)).fetchone()[0],0)

    def test_management_rejects_invalid_or_active_requests(self):
        route=f"conversations/{self.cid}"
        for title in (None,False,[]," ","x"*101):
            self.assertEqual(self.req("POST",route+"/rename",{"title":title})[0],400)
        self.assertEqual(self.req("POST",route+"/delete",{},headers={})[0],403)
        self.assertEqual(self.req("POST",route+"/delete",{},headers={"X-MY-Agent":"1","Origin":"https://example.invalid"})[0],403)
        entered = threading.Event()
        provider = self.server.engine.router.provider
        stream = provider.stream

        def wait_before_output(history, control):
            # Exercise management while a real turn is active, not while its
            # fixture is committing an unrelated first output chunk.
            entered.set()
            control.event.wait(3)
            control.check()
            yield from stream(history, control)

        with patch.object(provider, "stream", wait_before_output):
            mid = self.submit("wait")[1]["id"]
            self.assertTrue(entered.wait(2), "provider did not enter the active turn")
            self.assertEqual(self.req("POST", route+"/delete", {})[0], 409)
            self.assertEqual(self.req("GET", route)[0], 200)
            self.assertEqual(self.req("POST", f"messages/{mid}/cancel", {}),
                             (200, {"state": "cancelled"}))
        self.assertEqual(self.req("POST", route+"/delete", {})[0], 200)
        self.assertEqual(self.req("POST", route+"/delete", {})[0], 404)

    def test_explicit_empty_chat_title_survives_first_message(self):
        self.req("POST",f"conversations/{self.cid}/rename",{"title":"My plan"})
        self.events(self.submit("hello")[1]["id"])
        self.assertEqual(self.req("GET",f"conversations/{self.cid}")[1]["title"],"My plan")

    def test_startup_health_status_and_list(self):
        self.assertEqual(self.req("GET","health"),(200,{"status":"ok","version":1}))
        self.assertEqual(self.req("GET","conversations")[1][0]["id"],self.cid)
        self.assertEqual(self.req("GET","provider")[1]["state"],"DEMO / MOCK")

    def test_stream_order_replay_and_context(self):
        key=str(uuid.uuid4())
        status,job=self.submit("hello",key)
        self.assertEqual(status,202)
        self.assertEqual(self.submit("hello",key),(202,job))
        self.assertEqual(self.submit("changed",key)[0],409)
        self.assertEqual(self.submit("busy")[0],409)
        events=self.events(job["id"])
        self.assertGreater(len(events),1)
        self.assertEqual("".join(e["delta"] for e in events),"Synthetic reply")
        self.assertEqual(self.events(job["id"])[-1]["state"],"completed")
        rows=self.req("GET","conversations/"+self.cid)[1]["messages"]
        self.assertEqual([r["role"] for r in rows],["user","assistant"])
        self.assertEqual(len({r["id"] for r in rows}),2)
        self.events(self.submit("next")[1]["id"])
        self.assertEqual([r["role"] for r in self.server.engine.router.provider.history],["user","assistant","user"])

    def test_deep_research_progress_and_verified_answer_use_existing_sse(self):
        excerpt = "The calibration frequency is 45 hertz."

        class ResearchFixture(Fixture):
            def stream(self, history, control):
                time.sleep(.20)  # Let SSE send progress before the next phase.
                if control.max_output_tokens == 256:
                    yield json.dumps(["calibration frequency"])
                else:
                    yield json.dumps({"sections": [{"step": 1, "status": "supported",
                                      "passages": [{"citation": "K1", "quote": excerpt}]}]})

        self.stop()
        self.start(ResearchFixture())
        self.server.engine.knowledge.ingest_upload(
            "lab.txt", excerpt.encode(), approve=True, share=True,
        )
        mid = self.submit("/research What is the calibration frequency?")[1]["id"]
        frames = self.events(mid)
        self.assertTrue(any(x["state"] == "streaming" and "Planning" in x["delta"] for x in frames))
        self.assertTrue(any(x["state"] == "streaming" and "Checking excerpts" in x["delta"] for x in frames))
        self.assertEqual(frames[-1]["state"], "completed")
        self.assertIn("[K1] lab.txt", frames[-1]["delta"])
        self.assertFalse(any(excerpt in x["delta"] for x in frames[:-1]))

    def test_restart(self):
        done=self.submit("saved")[1]["id"]
        self.events(done)
        active,_=self.server.engine.store.reserve(self.cid,str(uuid.uuid4()),"in flight","demo","test")
        self.server.engine.store.append(active,"partial")
        self.stop()
        self.start(Fixture())
        self.assertEqual(self.events(done)[0]["delta"],"Synthetic reply")
        self.assertEqual(self.events(active),[dict(delta="partial",state="interrupted",error="server_restart")])

    def test_cancel(self):
        mid=self.submit("wait")[1]["id"]
        self.assertEqual(self.req("POST","messages/"+mid+"/cancel",{})[1]["state"],"cancelled")
        self.assertEqual(self.events(mid)[-1]["state"],"cancelled")

    def test_timeout_and_redaction(self):
        self.assertEqual(self.events(self.submit("wait")[1]["id"])[-1]["error"],"provider_timeout")
        self.assertEqual(self.events(self.submit("fail")[1]["id"])[-1]["error"],"provider_error")
        self.assertNotIn("fake-private",str(self.req("GET","conversations/"+self.cid)))

    def test_validation_origin_and_limits(self):
        for invalid in (4,False,[],None,"  ","x"*4001):
            self.assertEqual(self.submit(invalid)[0],400)
        self.assertEqual(self.submit("x"*40000)[0],413)
        self.assertEqual(self.req("POST","conversations",{},{"Origin":"https://example.invalid"})[0],403)
        self.assertEqual(self.req("GET","health",headers={"Host":"example.invalid"})[0],403)
        self.assertEqual(self.req("POST","conversations",{},headers={})[0],403)

    def test_unconfigured_and_profile_switch(self):
        self.stop()
        config=Config("Profile B","", "", "")
        self.start(ChatCompletions(config))
        self.assertEqual(self.req("GET","provider")[1],dict(provider="Profile B",model="",state="NOT CONFIGURED",
                                                            available=[],vision_available=False))
        self.assertEqual(self.submit("test")[0],503)
        self.assertEqual(self.req("GET","conversations/"+self.cid)[1]["messages"],[])

    def test_openai_wire_contract(self):
        observations=[]
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                observations.append((self.path,self.headers.get("Authorization")=="Bearer synthetic-key",body))
                if body["messages"][-1]["content"]=="reject":
                    self.send_error(401,"fake-private-credential")
                    return
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                for token,reason in [("fixture",None),(" text",None),("","stop")]:
                    event={"choices":[{"index":0,"delta":{"content":token},"finish_reason":reason}]}
                    self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())
                self.wfile.write(b'data: {"choices":[],"usage":{"prompt_tokens":23,"completion_tokens":4,"total_tokens":27,"completion_tokens_details":{"reasoning_tokens":1}}}\n\n')
                self.wfile.write(b"data: [DONE]\n\n")
        wire=ThreadingHTTPServer(("127.0.0.1",0),Upstream)
        thread=threading.Thread(target=wire.serve_forever)
        thread.start()
        try:
            self.stop()
            self.start(ChatCompletions(Config("contract-fixture","model-fixture",f"http://127.0.0.1:{wire.server_port}/v1","synthetic-key",2)))
            self.assertEqual(self.req("GET","provider")[1]["state"],"DISCONNECTED")
            key = str(uuid.uuid4())
            self.server.engine.memory.save("personal", "", "test-format", "Keep test reports concise",
                                          confirmed=True, share=True)
            first = self.submit("test", key)[1]["id"]
            self.assertEqual(self.events(first)[-1]["state"], "completed")
            self.assertEqual(self.submit("test", key)[1]["id"], first)
            path,auth,body=observations[0]
            self.assertEqual(path,"/v1/chat/completions")
            self.assertTrue(auth and body["stream"])
            self.assertEqual(body["messages"][0]["role"], "system")
            self.assertEqual(len(observations), 1)
            self.assertEqual([m["role"] for m in body["messages"]], ["system", "user", "user"])
            self.assertIn("Keep test reports concise", body["messages"][1]["content"])
            self.assertEqual(body["messages"][-1], dict(role="user",content="test"))
            self.assertEqual(self.req("GET","provider")[1]["state"],"CONNECTED")
            self.assertEqual(self.events(self.submit("reject")[1]["id"])[-1]["error"],"provider_auth")
            self.assertEqual(self.req("GET","provider")[1]["state"],"ERROR")
            from scripts.usage_baseline import baseline
            deadline = time.monotonic() + 2
            while True:
                with self.server.engine.store.tx(False) as db:
                    rows = [dict(row) for row in db.execute("SELECT * FROM model_usage ORDER BY started")]
                    report = baseline(db)
                if (len(rows) == 2 and rows[-1]["finished"]) or time.monotonic() > deadline:
                    break
                time.sleep(.01)
            self.assertEqual(len(observations), 2)
            self.assertEqual(len({row["id"] for row in rows}), 2)
            self.assertEqual([row["success"] for row in rows], [1, 0])
            self.assertEqual(rows[0]["thinking_tokens"], 1)
            self.assertIsNone(rows[1]["prompt_tokens"])
            self.assertLessEqual(rows[0]["first_ms"], rows[0]["provider_ms"])
            self.assertLessEqual(rows[0]["provider_ms"], rows[0]["app_ms"])
            self.assertEqual(rows[0]["context_chars"], sum(len(m["content"]) for m in body["messages"]))
            second_payload = observations[1][2]["messages"]
            self.assertGreater(len(second_payload), len(body["messages"]))
            self.assertEqual(rows[1]["context_chars"], sum(len(m["content"]) for m in second_payload))
            self.assertEqual(report[0]["external_calls"], 0)
            self.assertEqual(report[0]["retries"], 0)
            self.assertEqual(report[0]["avg_total_tokens"], 27)
            self.assertNotIn("synthetic-key", str(rows))
            self.assertNotIn("reject", str(rows))
            # A fresh submission during the auth cooldown fails locally.
            blocked = self.submit("retry immediately")[1]["id"]
            self.assertEqual(self.events(blocked)[-1]["error"], "provider_auth")
            self.assertEqual(len(observations), 2)
            from scripts.context_performance import report as performance_report
            with self.server.engine.store.tx(False) as db:
                performance, = performance_report(db)
            self.assertEqual(performance["successful_streams"], 1)
            self.assertEqual(performance["auth_failures"], 1)
            self.assertEqual(performance["attempts_per_dispatched_turn"], 1)
            self.assertEqual(performance["external_calls_by_category"], {"conversation": 0})
            if os.getenv("SORA_PRINT_FIXTURE_BASELINE") == "1":
                print(json.dumps(report[0]))
        finally:
            wire.shutdown();thread.join();wire.server_close()

    def test_explicit_knowledge_lookup_uses_one_provider_call(self):
        class RecordingFixture(Fixture):
            calls = []
            def stream(self, messages, control):
                self.calls.append(control.knowledge)
                if control.knowledge:
                    assert len(messages) == 1
                    yield json.dumps({"status":"supported","passages":[
                        {"citation":"K1","quote":"Restore SQLite snapshots to a new file."}]})
                else:
                    yield from super().stream(messages, control)

        self.stop()
        provider = RecordingFixture()
        self.start(provider)
        source = self.path.parent / "guide.md"
        source.write_text("# Recovery\nRestore SQLite snapshots to a new file.")
        self.server.engine.knowledge.ingest(source, approve=True, share=True)
        for question in ("SQLite snapshots", "/kb SQLite snapshots"):
            mid = self.submit(question)[1]["id"]
            self.assertEqual(self.events(mid)[-1]["state"], "completed")
        state = self.events(self.submit("/kb weather forecast")[1]["id"])
        self.assertIn("insufficient verified evidence", "".join(e["delta"] for e in state))
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(provider.calls[0], "")
        self.assertIn("Restore SQLite snapshots", provider.calls[1])

    def test_config_validation_and_private_repr(self):
        with patch.dict(os.environ,{"MY_AGENT_BASE_URL":"http://external.invalid","MY_AGENT_API_KEY":"private-value"}):
            with self.assertRaisesRegex(ValueError,"invalid_provider_configuration"):
                Config.load()
        self.assertNotIn("private-value",repr(Config("n","m","https://example.invalid/v1","private-value")))

    def test_no_tool_authority(self):
        class Owner:
            def permits(self,*args):
                raise AssertionError("empty registry should reject before authorization")
        self.assertFalse(ToolPolicy().authorize("shell","owner","synthetic",Owner()).allowed)

    def test_database_lock(self):
        with self.assertRaises(BlockingIOError):
            make_server(self.path,Fixture(),0)

    def test_unknown_schema_is_preserved(self):
        import sqlite3
        path=self.path.with_name("future.sqlite3")
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(RuntimeError,"unsupported_database_version"):
            make_server(path,Fixture(),0)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],99)

    def test_invalid_configuration_still_serves_history(self):
        self.stop()
        with patch.dict(os.environ,{"MY_AGENT_TIMEOUT":"NaN"}):
            self.start(configured_provider())
        self.assertEqual(self.req("GET","provider")[1]["state"],"ERROR")
        self.assertEqual(self.submit("test"),(503,{"error":"invalid_provider_configuration"}))
        self.assertEqual(self.req("GET","conversations/"+self.cid)[0],200)

    def test_shutdown_preserves_partial(self):
        mid=self.submit("wait")[1]["id"]
        deadline=time.monotonic()+1
        while not self.server.engine.store.message(mid)["text"] and time.monotonic()<deadline:
            time.sleep(.01)
        self.server.engine.shutdown()
        event=self.events(mid)[-1]
        self.assertEqual(event,dict(delta="Synthetic ",state="interrupted",error="server_shutdown"))
