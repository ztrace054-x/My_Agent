"""One SQLite connection per transaction. Message sequence is independent of clock time."""
import sqlite3
import logging
from threading import Lock
from time import monotonic
from .operations import event
from .usage import estimate_nano_usd, PRICE_VERSION
from pathlib import Path
from .knowledge import SCHEMA as KNOWLEDGE_SCHEMA
from .memory import SCHEMA as MEMORY_SCHEMA, initialize_memory
from .workspace_schema import SCHEMA as WORKSPACE_SCHEMA
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

BUSY_TIMEOUT = .25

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
        self._publication = Lock()
        with self.tx(create=True) as db:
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
            db.execute("""CREATE TABLE IF NOT EXISTS model_usage(
                id TEXT PRIMARY KEY, message TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                attempt_index INTEGER NOT NULL, started TEXT NOT NULL, finished TEXT,
                provider_ms REAL, first_ms REAL, app_ms REAL, success INTEGER,
                context_messages INTEGER, context_chars INTEGER, prompt_tokens INTEGER,
                completion_tokens INTEGER, thinking_tokens INTEGER, tool_tokens INTEGER,
                total_tokens INTEGER, external_calls INTEGER NOT NULL DEFAULT 0)""")
            usage_columns = {row[1] for row in db.execute("PRAGMA table_info(model_usage)")}
            for column, datatype in (
                ("task_category", "TEXT"), ("cached_input_tokens", "INTEGER"),
                ("cache_creation_input_tokens", "INTEGER"), ("endpoint", "TEXT"),
                ("request_bytes", "INTEGER"), ("local_tools", "INTEGER"),
                ("price_version", "TEXT"), ("estimate_nano_usd", "INTEGER"),
                ("reserved_nano_usd", "INTEGER"),
            ):
                if column not in usage_columns:
                    db.execute(f"ALTER TABLE model_usage ADD COLUMN {column} {datatype}")
            db.execute("""CREATE TABLE IF NOT EXISTS paid_request_budget(
                provider TEXT PRIMARY KEY CHECK(provider IN ('OpenAI','Anthropic')),
                day TEXT NOT NULL, day_count INTEGER NOT NULL CHECK(day_count >= 0),
                month_count INTEGER NOT NULL CHECK(month_count >= day_count))""")
            for statement in (*MEMORY_SCHEMA, *KNOWLEDGE_SCHEMA, *WORKSPACE_SCHEMA):
                db.execute(statement)
            source_columns = {row[1] for row in db.execute("PRAGMA table_info(knowledge_chunks)")}
            if "source_line_start" not in source_columns:
                db.execute("ALTER TABLE knowledge_chunks ADD COLUMN source_line_start INTEGER CHECK(source_line_start >= 1)")
            if "source_line_edges" not in source_columns:
                db.execute("ALTER TABLE knowledge_chunks ADD COLUMN source_line_edges "
                           "INTEGER CHECK(source_line_edges BETWEEN 0 AND 3)")
            db.execute("""CREATE TABLE IF NOT EXISTS local_tasks(
                id TEXT PRIMARY KEY, plan TEXT NOT NULL, state TEXT NOT NULL, receipts TEXT NOT NULL)""")
            db.execute("""UPDATE local_tasks SET state='interrupted'
                          WHERE state IN ('ready','executing','verifying')""")
            self.memory_terms_rebuilt = initialize_memory(db)
            db.execute("INSERT INTO events(message,event,time) SELECT id,'interrupted',? FROM messages WHERE state='streaming'", (now(),))
            db.execute("UPDATE messages SET state='interrupted',error='server_restart' WHERE state='streaming'")

    @contextmanager
    def tx(self, write=True, *, create=False, timeout=BUSY_TIMEOUT):
        mode = "rwc" if create else "rw"
        uri = Path(self.path).absolute().as_uri() + "?mode=" + mode
        db = sqlite3.connect(uri, uri=True, timeout=timeout)
        started = monotonic()
        phase = "begin"
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            phase = "write" if write else "read"
            yield db
            phase = "commit"
            if write:
                # Keep new polling snapshots out of a pending rollback-journal
                # commit. Never hold this gate during application work or SSE IO.
                with self._publish(timeout):
                    db.commit()
            else:
                db.commit()
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 255
            if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                event("sqlite_contention", "storage", level=logging.WARNING, stage=phase,
                      reason="busy" if code == sqlite3.SQLITE_BUSY else "locked",
                      duration_ms=int(1000 * (monotonic() - started)))
            raise
        finally:
            db.close()

    @contextmanager
    def _publish(self, timeout):
        if not self._publication.acquire(timeout=timeout):
            event("sqlite_contention", "storage", level=logging.WARNING, stage="publication")
            error = sqlite3.OperationalError("database is locked")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise error
        try:
            yield
        finally:
            self._publication.release()

    def reserve_paid_request(self, provider, caps, *, day=None):
        # Count reservations, not final responses: canceled and failed requests
        # can still be billed. This ledger is independent of chat deletions.
        day = now()[:10] if day is None else day
        daily_limit, monthly_limit = caps
        with self.tx() as db:
            record = db.execute("SELECT day,day_count,month_count FROM paid_request_budget WHERE provider=?",
                                (provider,)).fetchone()
            if record is not None and day < record["day"]:
                return False  # A backwards clock cannot reopen a spent window.
            daily = record["day_count"] if record and day == record["day"] else 0
            monthly = record["month_count"] if record and day[:7] == record["day"][:7] else 0
            if daily >= daily_limit or monthly >= monthly_limit:
                return False
            db.execute("""INSERT INTO paid_request_budget VALUES(?,?,?,?)
                ON CONFLICT(provider) DO UPDATE SET day=excluded.day,day_count=excluded.day_count,
                month_count=excluded.month_count""", (provider, day, daily + 1, monthly + 1))
            return True

    def paid_budget_status(self, provider, caps):
        day = now()[:10]
        with self.tx(False) as db:
            row = db.execute("SELECT day,day_count,month_count FROM paid_request_budget WHERE provider=?",
                             (provider,)).fetchone()
        if row and day < row["day"]:
            return {"daily_remaining": 0, "monthly_remaining": 0}
        daily = row["day_count"] if row and day == row["day"] else 0
        monthly = row["month_count"] if row and day[:7] == row["day"][:7] else 0
        return {"daily_remaining": max(0, caps[0] - daily), "monthly_remaining": max(0, caps[1] - monthly)}

    def begin_attempt(self, mid, attempt, index):
        with self.tx() as db:
            db.execute("""INSERT INTO model_usage
                (id,message,attempt_index,started,context_messages,context_chars,task_category,endpoint,request_bytes)
                VALUES (?,?,?,?,?,?,?,?,?)""", (attempt.id, mid, index, attempt.started,
                                               attempt.context_messages, attempt.context_chars, attempt.category,
                                               *attempt.wire_metadata()))
            db.execute("UPDATE model_usage SET reserved_nano_usd=? WHERE id=?",
                       (attempt.reservation, attempt.id))

    def record_usage(self, mid, attempts, app_ms):
        if not attempts:
            return
        with self.tx() as db:
            message = db.execute("SELECT provider,model FROM messages WHERE id=?", (mid,)).fetchone()
            if message is None:
                # Deletion after terminal publication also deletes its usage.
                return
            provider, model = message
            for index, attempt in enumerate(attempts):
                tokens = attempt.reported_tokens()
                db.execute("""INSERT INTO model_usage
                    (id,message,attempt_index,started,finished,provider_ms,first_ms,app_ms,
                     success,context_messages,context_chars,prompt_tokens,completion_tokens,
                     thinking_tokens,total_tokens,cached_input_tokens,cache_creation_input_tokens,
                     task_category,endpoint,request_bytes)
                     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET finished=excluded.finished,
                    provider_ms=excluded.provider_ms,first_ms=excluded.first_ms,app_ms=excluded.app_ms,
                    success=excluded.success,prompt_tokens=excluded.prompt_tokens,
                    completion_tokens=excluded.completion_tokens,thinking_tokens=excluded.thinking_tokens,
                    total_tokens=excluded.total_tokens,cached_input_tokens=excluded.cached_input_tokens,
                    cache_creation_input_tokens=excluded.cache_creation_input_tokens,
                    endpoint=COALESCE(model_usage.endpoint,excluded.endpoint),
                    request_bytes=COALESCE(model_usage.request_bytes,excluded.request_bytes)""",
                    (attempt.id, mid, index, attempt.started, attempt.finished,
                     attempt.provider_ms, attempt.first_ms, app_ms, attempt.success,
                     attempt.context_messages, attempt.context_chars, tokens.get("prompt_tokens"),
                     tokens.get("completion_tokens"), tokens.get("thinking_tokens"), tokens.get("total_tokens"),
                     tokens.get("cached_input_tokens"), tokens.get("cache_creation_input_tokens"),
                     attempt.category, *attempt.wire_metadata()))
                cost = estimate_nano_usd(model, tokens) if provider == "OpenAI" else None
                db.execute("""UPDATE model_usage SET local_tools=?,price_version=?,estimate_nano_usd=?,
                           reserved_nano_usd=? WHERE id=?""",
                           (attempt.tool_count, PRICE_VERSION if cost is not None else None,
                            cost, attempt.reservation, attempt.id))

    def task_usage(self, mid):
        with self.tx(False) as db:
            rows = [dict(row) for row in db.execute("""SELECT u.*,m.provider,m.model,m.state
                FROM model_usage u JOIN messages m ON m.id=u.message
                WHERE u.message=? ORDER BY attempt_index""", (mid,))]
        estimates = [row["estimate_nano_usd"] for row in rows]
        return {"attempts": rows, "started": len(rows),
                "completed": sum(row["success"] == 1 for row in rows),
                "estimate_nano_usd": sum(estimates) if estimates and None not in estimates else None}

    def create(self):
        chat = dict(id=uid(), title="New conversation", created=now())
        with self.tx() as db:
            db.execute("INSERT INTO chats VALUES(:id,:title,:created)", chat)
        return chat

    def list(self, *, limit=-1, offset=0):
        with self.tx(False) as db:
            rows = db.execute("""
                SELECT c.*, COALESCE((SELECT MAX(time) FROM messages WHERE chat=c.id), c.created) AS updated
                FROM chats c ORDER BY updated DESC, c.rowid DESC LIMIT ? OFFSET ?
            """, (limit, offset))
            return [dict(row) for row in rows]

    def rename(self, cid, title, *, limit=-1):
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 100:
            raise Problem(400, "invalid_title")
        with self.tx() as db:
            if not db.execute("UPDATE chats SET title=? WHERE id=?", (title.strip(), cid)).rowcount:
                raise Problem(404, "unknown_conversation")
        return self.chat(cid, limit=limit)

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

    def chat(self, cid, *, limit=-1, before=None):
        with self.tx(False) as db:
            row = db.execute("SELECT * FROM chats WHERE id=?", (cid,)).fetchone()
            if not row:
                raise Problem(404, "unknown_conversation")
            if before is None:
                messages = db.execute(
                    "SELECT * FROM messages WHERE chat=? ORDER BY seq DESC LIMIT ?", (cid, limit))
            else:
                messages = db.execute(
                    "SELECT * FROM messages WHERE chat=? AND seq<? ORDER BY seq DESC LIMIT ?", (cid, before, limit))
            return dict(row) | {"messages": [dict(message) for message in reversed(messages.fetchall())]}

    def ready(self):
        # Exercise the writer reservation without modifying application data.
        with self.tx() as db:
            db.execute("SELECT seq FROM messages LIMIT 1").fetchone()

    @staticmethod
    def existing(db, cid, request, text):
        old = db.execute(
            "SELECT id, text FROM messages WHERE chat=? AND request=? ORDER BY seq",
            (cid, request),
        ).fetchall()
        if old:
            if old[0]["text"] != text:
                raise Problem(409, "idempotency_conflict")
            return old[1]["id"]
        return None

    def lookup(self, cid, request, text):
        try:
            with self.tx(False) as db:
                return self.existing(db, cid, request, text)
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 255) != sqlite3.SQLITE_BUSY:
                raise
            # A duplicate submit can overlap the previous turn's final commit.
            # Reopen exactly once, read-only. An absent row must never turn a
            # failed lookup into permission to reserve or dispatch new work.
            event("sqlite_contention", "storage", stage="duplicate_lookup", reason="busy")
            with self.tx(False) as db:
                mid = self.existing(db, cid, request, text)
            if mid is None:
                raise
            return mid

    def reserve(self, cid, request, text, provider, model):
        with self.tx() as db:
            if not db.execute("SELECT 1 FROM chats WHERE id=?", (cid,)).fetchone():
                raise Problem(404, "unknown_conversation")
            if mid := self.existing(db, cid, request, text):
                return mid, False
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

    def context(self,cid,request, *, overflow=None):
        with self.tx(False) as db:
            rows = db.execute("""SELECT m.id,m.time,m.role,m.text,m.request FROM messages m WHERE m.chat=? AND m.state='completed'
                AND (m.request=? OR EXISTS (SELECT 1 FROM messages a WHERE a.chat=m.chat AND
                a.request=m.request AND a.role='assistant' AND a.state='completed'))
                ORDER BY seq DESC LIMIT 31""",(cid,request))
            history = []
            size = 0
            for r in rows:
                size += len(r["text"])
                if size > 48000:
                    # Only the directly preceding completed turn can supply a
                    # repair. Keep it separate from normal routing and history.
                    if overflow is not None and len(history) in {1, 2}:
                        owner = next(rows, None) if r["role"] == "assistant" and len(history) == 1 else r
                        if (owner is not None and owner["role"] == "user"
                                and owner["request"] == (r["request"] if len(history) == 1 else prior_request)
                                and owner["request"] != request and len(owner["text"]) <= 280
                                and (len(history) == 1 and r["role"] == "assistant"
                                     or len(history) == 2 and history[-1]["role"] == "assistant")):
                            overflow.append({k: owner[k] for k in ("id", "time", "role", "text")})
                    break
                prior_request = r["request"]
                history.append({k: r[k] for k in ("id", "time", "role", "text")})
            history.reverse()
            if history and history[0]["role"] == "assistant":
                history.pop(0)
            return history

    def message(self, mid, *, timeout=BUSY_TIMEOUT):
        deadline = monotonic() + timeout
        # Wait behind an in-flight commit, but release the gate BEFORE
        # entering SQLite. A writer that spilled dirty pages can already
        # hold EXCLUSIVE and must be able to reach commit to unblock us.
        with self._publish(timeout):
            remaining = max(0, deadline - monotonic())
        with self.tx(False, timeout=remaining) as db:
            r=db.execute("SELECT * FROM messages WHERE id=? AND role='assistant'",(mid,)).fetchone()
            if not r:
                raise Problem(404,"unknown_message")
            return dict(r)

    def append(self,mid,text):
        with self.tx() as db:
            return db.execute("UPDATE messages SET text=text||? WHERE id=? AND state='streaming'",(text,mid)).rowcount

    def research_progress(self, mid, stage, text):
        with self.tx() as db:
            changed = db.execute(
                "UPDATE messages SET text=text||? WHERE id=? AND state='streaming'",
                (text, mid),
            ).rowcount
            if changed:
                db.execute("INSERT INTO events(message,event,time) VALUES(?,?,?)",
                           (mid, f"research_{stage}", now()))
            return changed

    def finish(self, mid, state, error=None, *, text=""):
        with self.tx() as db:
            changed = db.execute(
                "UPDATE messages SET state=?,error=?,text=text||? WHERE id=? AND state='streaming'",
                (state, error, text, mid),
            ).rowcount
            if changed:
                db.execute("INSERT INTO events(message,event,time) VALUES(?,?,?)",(mid,state,now()))
            return changed
