"""One SQLite connection per transaction. Message sequence is independent of clock time."""
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def uid():
    return str(uuid.uuid4())

class Problem(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code

class Store:
    def __init__(self, path):
        self.path = path
        with self.tx() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for sql in (
                    "CREATE TABLE chats(id TEXT PRIMARY KEY,title TEXT NOT NULL,created TEXT NOT NULL)",
                    """CREATE TABLE messages(seq INTEGER PRIMARY KEY,id TEXT UNIQUE NOT NULL,
                    chat TEXT NOT NULL REFERENCES chats(id),request TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user','assistant')), text TEXT NOT NULL,
                    time TEXT NOT NULL,state TEXT NOT NULL, error TEXT, provider TEXT, model TEXT,
                    UNIQUE(chat,request,role))""",
                    "CREATE UNIQUE INDEX one_active ON messages(chat) WHERE state='streaming'",
                    "CREATE INDEX ordered_history ON messages(chat,seq)",
                    "CREATE TABLE events(seq INTEGER PRIMARY KEY,message TEXT NOT NULL,event TEXT NOT NULL,time TEXT NOT NULL)",
                    "PRAGMA user_version=1",
                ):
                    db.execute(sql)
            elif version != 1:
                raise RuntimeError("unsupported_database_version")
            db.execute("INSERT INTO events(message,event,time) SELECT id,'interrupted',? FROM messages WHERE state='streaming'", (now(),))
            db.execute("UPDATE messages SET state='interrupted',error='server_restart' WHERE state='streaming'")

    @contextmanager
    def tx(self, write=True):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        finally:
            db.close()

    def create(self):
        chat = dict(id=uid(), title="New conversation", created=now())
        with self.tx() as db:
            db.execute("INSERT INTO chats VALUES(:id,:title,:created)", chat)
        return chat

    def list(self):
        with self.tx(False) as db:
            return [dict(r) for r in db.execute("SELECT c.*, COALESCE((SELECT MAX(time) FROM messages WHERE chat=c.id),c.created) AS updated FROM chats c ORDER BY updated DESC, c.rowid DESC")]

    def rename(self, cid, title):
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 100:
            raise Problem(400, "invalid_title")
        with self.tx() as db:
            if not db.execute("UPDATE chats SET title=? WHERE id=?", (title.strip(), cid)).rowcount:
                raise Problem(404, "unknown_conversation")
        return self.chat(cid)

    def delete(self, cid):
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM chats WHERE id=?", (cid,)).fetchone():
                raise Problem(404, "unknown_conversation")
            if db.execute("SELECT 1 FROM messages WHERE chat=? AND state='streaming'", (cid,)).fetchone():
                raise Problem(409, "turn_in_progress")
            db.execute("DELETE FROM events WHERE message IN (SELECT id FROM messages WHERE chat=?)", (cid,))
            db.execute("DELETE FROM messages WHERE chat=?", (cid,))
            db.execute("DELETE FROM chats WHERE id=?", (cid,))
        return {"deleted": cid}

    def chat(self, cid):
        with self.tx(False) as db:
            row = db.execute("SELECT * FROM chats WHERE id=?", (cid,)).fetchone()
            if not row:
                raise Problem(404, "unknown_conversation")
            return dict(row) | {"messages": [dict(m) for m in db.execute("SELECT * FROM messages WHERE chat=? ORDER BY seq", (cid,))]}

    def reserve(self, cid, request, text, provider, model):
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM chats WHERE id=?", (cid,)).fetchone():
                raise Problem(404, "unknown_conversation")
            old = db.execute("SELECT id,role,text FROM messages WHERE chat=? AND request=? ORDER BY seq",(cid,request)).fetchall()
            if old:
                if old[0]["text"] != text:
                    raise Problem(409, "idempotency_conflict")
                return old[1]["id"], False
            if db.execute("SELECT 1 FROM messages WHERE chat=? AND state='streaming'",(cid,)).fetchone():
                raise Problem(409, "turn_in_progress")
            if not db.execute("SELECT 1 FROM messages WHERE chat=? LIMIT 1",(cid,)).fetchone():
                db.execute("UPDATE chats SET title=? WHERE id=? AND title='New conversation'", (text[:64],cid))
            mid = uid()
            for role,ident,content,state in [('user',uid(),text,'completed'),('assistant',mid,'','streaming')]:
                db.execute("INSERT INTO messages(id,chat,request,role,text,time,state,provider,model) VALUES(?,?,?,?,?,?,?,?,?)",
                           (ident,cid,request,role,content,now(),state,provider,model))
            db.execute("INSERT INTO events(message,event,time) VALUES(?,?,?)",(mid,"started",now()))
            return mid, True

    def context(self,cid,request):
        with self.tx(False) as db:
            rows = db.execute("""SELECT m.role,m.text FROM messages m WHERE m.chat=? AND m.state='completed'
                AND (m.request=? OR EXISTS (SELECT 1 FROM messages a WHERE a.chat=m.chat AND
                a.request=m.request AND a.role='assistant' AND a.state='completed'))
                ORDER BY seq DESC LIMIT 31""",(cid,request))
            history = []
            size = 0
            for r in rows:
                size += len(r["text"])
                if size > 48000:
                    break
                history.append(dict(r))
            history.reverse()
            if history and history[0]["role"] == "assistant":
                history.pop(0)
            return history

    def message(self,mid):
        with self.tx(False) as db:
            r=db.execute("SELECT * FROM messages WHERE id=? AND role='assistant'",(mid,)).fetchone()
            if not r:
                raise Problem(404,"unknown_message")
            return dict(r)

    def append(self,mid,text):
        with self.tx() as db:
            return db.execute("UPDATE messages SET text=text||? WHERE id=? AND state='streaming'",(text,mid)).rowcount

    def finish(self,mid,state,error=None):
        with self.tx() as db:
            changed=db.execute("UPDATE messages SET state=?,error=? WHERE id=? AND state='streaming'",(state,error,mid)).rowcount
            if changed:
                db.execute("INSERT INTO events(message,event,time) VALUES(?,?,?)",(mid,state,now()))
            return changed
