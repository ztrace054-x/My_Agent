"""Single-owner Linux local HTTP API and UI."""
import fcntl
import json
import os
import re
import socket
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from app.core.config import unique_object, reject_constant
from .store import Store, Problem
from .engine import Engine
from .providers import configured_provider, ProviderRouter

ASSETS=Path(__file__).resolve().parents[2]/"web/dist"
TYPES={"index.html":"text/html","style.css":"text/css","app.js":"text/javascript","live.js":"text/javascript","mock.js":"text/javascript"}
ROOT="/api/v1/"
ID=r"[a-f0-9-]{36}"

class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
    def log_message(self,*args):
        pass
    def log_error(self,*args):
        pass
    def headers_for(self,status,mime,size=None):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if size is not None:
            self.send_header("Content-Length",str(size))
        self.end_headers()
    def reply(self,status,obj):
        body=json.dumps(obj).encode()
        self.headers_for(status,"application/json",len(body))
        self.wfile.write(body)
    def check(self):
        port=self.server.server_port
        hosts={f"127.0.0.1:{port}",f"localhost:{port}"}
        host=self.headers.get("Host","")
        if host not in hosts or self.headers.get("Origin",f"http://{host}")!=f"http://{host}":
            raise Problem(403,"invalid_origin")
        if self.command=="POST" and self.headers.get("X-MY-Agent")!="1":
            raise Problem(403,"missing_local_header")
    def body(self):
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"):
            raise Problem(415,"json_required")
        try:
            size=int(self.headers["Content-Length"])
            if not 0<size<=32768:
                raise Problem(413,"request_size")
            obj=json.loads(self.rfile.read(size), object_pairs_hook=unique_object, parse_constant=reject_constant)
            if type(obj)!=dict:
                raise ValueError
            return obj
        except (ValueError,TypeError,RecursionError):
            raise Problem(400,"invalid_json") from None
    def route(self):
        started = time.monotonic()
        self.check()
        engine=self.server.engine
        store=engine.store
        if not self.path.startswith(ROOT):
            name=self.path[1:] or "index.html"
            if self.command!="GET" or name not in TYPES:
                raise Problem(404,"not_found")
            data=(ASSETS/name).read_bytes()
            self.headers_for(200,TYPES[name],len(data))
            self.wfile.write(data)
            return
        path=self.path[len(ROOT):]
        if self.command=="GET":
            if path=="health":
                return self.reply(200,{"status":"ok","version":1})
            if path=="provider":
                return self.reply(200,engine.router.status())
            if path=="conversations":
                return self.reply(200,store.list())
            if m:=re.fullmatch("conversations/("+ID+")",path):
                return self.reply(200,store.chat(m[1]))
            if m:=re.fullmatch("messages/("+ID+")/events",path):
                mid=m[1]
                row=store.message(mid)
                self.headers_for(200,"text/event-stream")
                offset=0
                while True:
                    delta=row["text"][offset:]
                    if delta or row["state"]!="streaming":
                        event=json.dumps(dict(delta=delta,state=row["state"],error=row["error"]))
                        self.wfile.write(("data: "+event+"\n\n").encode())
                        self.wfile.flush()
                        offset=len(row["text"])
                    if row["state"]!="streaming":
                        return
                    time.sleep(.045)
                    row=store.message(mid)
        else:
            obj=self.body()
            if path=="conversations" and not obj:
                return self.reply(201,store.create())
            if (m:=re.fullmatch("conversations/("+ID+")/delete",path)) and not obj:
                return self.reply(200,store.delete(m[1]))
            if (m:=re.fullmatch("conversations/("+ID+")/rename",path)) and set(obj)=={"title"}:
                return self.reply(200,store.rename(m[1],obj["title"]))
            if m:=re.fullmatch("conversations/("+ID+")/messages",path):
                if engine.router.provider.name in ("GroqCloud", "Gemini") and obj.pop("approved_context",None) is not True:
                    raise Problem(403,"context_approval_required")
                text=obj.get("text")
                request=obj.get("request_id")
                if set(obj)!={"text","request_id"} or type(text)!=str or not text.strip() or len(text)>4000 or type(request)!=str:
                    raise Problem(400,"invalid_message")
                try:
                    text.encode("utf-8")
                    if str(uuid.UUID(request))!=request:
                        raise ValueError
                except ValueError:
                    raise Problem(400,"invalid_message") from None
                return self.reply(202,{"id":engine.submit(m[1],request,text.strip(),started)})
            if (m:=re.fullmatch("messages/("+ID+")/cancel",path)) and not obj:
                return self.reply(200,{"state":engine.cancel(m[1])})
        raise Problem(404,"not_found")
    def do_GET(self):
        try:
            self.route()
        except Problem as exc:
            self.reply(exc.status,{"error":exc.code})
        except (ConnectionError,socket.timeout):
            return
        except Exception:
            self.reply(500,{"error":"service_error"})
    do_POST=do_GET

def make_server(path,provider,port=8001):
    path=Path(path)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    try:
        server.db_lock=open(str(path)+".lock","a")
        fcntl.flock(server.db_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        server.engine=Engine(Store(path),ProviderRouter(provider))
    except BaseException:
        if hasattr(server,"db_lock"):
            server.db_lock.close()
        server.server_close()
        raise
    return server

def main():
    os.umask(0o077)
    try:
        p=configured_provider()
        server=make_server(os.environ.get("MY_AGENT_DB",Path.home()/".local/share/my-agent/conversations.sqlite3"),p)
    except (ValueError,OSError,RuntimeError):
        raise SystemExit("Startup failed. Check local port, database and provider configuration.") from None
    print(f"MY_AGENT on http://127.0.0.1:{server.server_port} (Ctrl+C to stop)",flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.engine.shutdown()
        server.server_close()
        server.db_lock.close()

if __name__=="__main__":
    main()
