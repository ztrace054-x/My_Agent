"""Owner-managed durable memory. Only explicit owner approval supplies write authority."""
import json
import logging
import re
import sqlite3
import time
import unicodedata
import uuid
from collections import Counter
from datetime import datetime, timezone

from .retrieval import CANDIDATES, configured, fused_ranks, json_bytes, semantic_scores
from .task_language import fold_intent
from .tokenizer import word_tokens

MEMORY_TERM_INDEX_VERSION = 2

PERSONAL_TYPES = {"preference", "goal"}
CATEGORIES = {"personal", "project", "decision", "task"} | PERSONAL_TYPES
RECALL_CUES = {
    "preference": ("what are my preferences", "list my preferences",
                   "what are my saved preferences", "list my saved preferences", "আমার পছন্দগুলো কী",
                   "আমার পছন্দগুলো দেখাও", "cuáles son mis preferencias", "lista mis preferencias"),
    "goal": ("what are my goals", "list my goals", "আমার লক্ষ্যগুলো কী", "আমার লক্ষ্যগুলো দেখাও",
             "cuáles son mis metas", "lista mis metas"),
    "decision": ("what did we decide", "list our decisions", "আমাদের সিদ্ধান্তগুলো কী",
                 "আমাদের সিদ্ধান্তগুলো দেখাও", "cuáles son nuestras decisiones",
                 "lista nuestras decisiones"),
}
RECALL_CATEGORY = {fold_intent(cue): kind for kind, cues in RECALL_CUES.items() for cue in cues}
AUTO_SOURCE = "owner-auto"
INFERRED_SOURCE = "owner-inference"
KEEP_EXPIRY = object()
PLAN_STATES = ("open", "in_progress", "blocked", "done")
PLAN_PRIORITIES = ("low", "normal", "high")
PLAN_FIELDS = {"state", "priority", "due"}
AUDIT_METADATA = {
    "memory": "TEXT REFERENCES owner_memories(id) ON DELETE CASCADE",
    "revision": "INTEGER",
    "source": "TEXT",
}
PROJECT_SCOPE = r"(?<!\w)@project:([a-z0-9_-]+)"
PROJECT_MARKERS_BN = frozenset(("প্রজেক্ট", "প্রজেক্টের", "প্রকল্প", "প্রকল্পের"))
IDENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
WORKSPACE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
SECRET = re.compile(r"password|passwd|passphrase|api[ _-]?key|access[ _-]?token|secret|private key|bearer\s|authorization:|://[^\s/]+:[^\s/]+@|AIza[\w-]{20}|\b(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)|[A-Za-z0-9_+/=-]{32,}", re.I)
STOP = set("a an the what is are my me i our your about how to for with of in on please do we and this that tell project personal decision task".split())
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS memory_capture_settings(
    owner TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))""",
    """CREATE TABLE IF NOT EXISTS owner_memories(
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL, category TEXT NOT NULL,
    topic TEXT NOT NULL, content TEXT NOT NULL, normalized TEXT NOT NULL, share INTEGER NOT NULL,
    source TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, expires TEXT,
    version INTEGER NOT NULL, UNIQUE(owner,project,category,topic),UNIQUE(owner,project,normalized))""",
    """CREATE TABLE IF NOT EXISTS memory_terms(term TEXT NOT NULL, memory TEXT NOT NULL
    REFERENCES owner_memories(id) ON DELETE CASCADE, PRIMARY KEY(term,memory))""",
    "CREATE INDEX IF NOT EXISTS memory_term_parent ON memory_terms(memory)",
    """CREATE TABLE IF NOT EXISTS memory_term_index(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS memory_audit(id INTEGER PRIMARY KEY,owner TEXT NOT NULL,
    operation TEXT NOT NULL, affected INTEGER NOT NULL, time TEXT NOT NULL)""",
)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def words(text):
    return set(word_tokens(text.casefold())) - STOP


def index_terms(content, topic, project):
    return words(f"{content} {topic.replace('-', ' ')} {project}")


def rebuild_term_index(db):
    """Reindex inside the caller's write transaction; return the new count, or None."""
    row = db.execute("SELECT version FROM memory_term_index WHERE singleton=1").fetchone()
    if row is not None:
        if row[0] != MEMORY_TERM_INDEX_VERSION:
            raise ValueError("Unsupported memory term index version")
        return None

    db.execute("DELETE FROM memory_terms")
    terms = (
        (term, ident)
        for ident, content, topic, project in db.execute(
            "SELECT id, content, topic, project FROM owner_memories"
        )
        for term in index_terms(content, topic, project)
    )
    count = db.executemany("INSERT INTO memory_terms(term,memory) VALUES(?,?)", terms).rowcount
    db.execute("INSERT INTO memory_term_index(singleton,version) VALUES(1,?)", (MEMORY_TERM_INDEX_VERSION,))
    return count


def planning_metadata(previous, changes):
    if changes is not None and (type(changes) is not dict or changes.keys() - PLAN_FIELDS):
        raise ValueError("Invalid planning fields")
    if previous is None and changes is None:
        return None
    result = {"state": "open", "priority": "normal", "due": None}
    if previous is not None:
        saved = json.loads(previous)
        if type(saved) is not dict or saved.keys() != PLAN_FIELDS:
            raise ValueError("Invalid planning fields")
        result.update(saved)
    if changes is not None:
        result.update(changes)
    if (result["state"] not in PLAN_STATES or result["priority"] not in PLAN_PRIORITIES
            or (result["due"] is not None and type(result["due"]) is not str)):
        raise ValueError("Invalid planning status, priority, or deadline")
    if result["due"] is not None:
        try:
            due = datetime.fromisoformat(result["due"])
            if due.utcoffset() is None:
                raise ValueError
            result["due"] = due.astimezone(timezone.utc).isoformat(timespec="microseconds")
        except (ValueError, OverflowError):
            raise ValueError("Use an ISO deadline with an explicit timezone") from None
    return result


def initialize_memory(db):
    """Add metadata-only revision links; older aggregate events stay unlinked."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(owner_memories)")}
    if "planning" not in columns:
        db.execute("ALTER TABLE owner_memories ADD COLUMN planning TEXT")
    columns = {row[1] for row in db.execute("PRAGMA table_info(memory_audit)")}
    for name, declaration in AUDIT_METADATA.items():
        if name not in columns:
            db.execute(f"ALTER TABLE memory_audit ADD COLUMN {name} {declaration}")
    db.execute("CREATE INDEX IF NOT EXISTS memory_audit_record ON memory_audit(memory,owner,id)")
    return rebuild_term_index(db)


def prompt_scope(query):
    scopes = set(re.findall(PROJECT_SCOPE, query.casefold()))
    if len(scopes) > 1:
        return None
    return next(iter(scopes), "my_agent" if re.search(r"\bmy_agent\b", query, re.I) else "")


def memory_excerpt(row):
    return {key: row[key] for key in ("id", "category", "project", "topic", "content", "updated",
                                      "expires", "source", "version")}


def validate_text(value):
    if not isinstance(value, str):
        raise ValueError("Invalid memory text")
    value = unicodedata.normalize("NFKC", value)
    if not 3 <= len(value.strip()) <= 1000 or SECRET.search(value) or any(unicodedata.category(c) in {"Cc","Cf"} for c in value):
        raise ValueError("Invalid or potentially sensitive memory text")
    return " ".join(value.split())


class Memory:
    def __init__(self, tx, owner="saad", *, embedder=..., minimum=None):
        self.tx = tx
        self.owner = owner
        default, threshold, _ = configured()
        self.embedder = default if embedder is ... else embedder
        self.minimum = threshold if minimum is None else minimum
        if not 0 < self.minimum <= 1:
            raise ValueError("Invalid relevance threshold")

    def capture_enabled(self):
        with self.tx(False) as db:
            return self._capture_enabled(db)

    def _capture_enabled(self, db):
        row = db.execute("SELECT enabled FROM memory_capture_settings WHERE owner=?", (self.owner,)).fetchone()
        return bool(row and row[0])

    def set_capture(self, enabled):
        with self.tx() as db:
            db.execute("INSERT INTO memory_capture_settings VALUES (?,?) "
                       "ON CONFLICT(owner) DO UPDATE SET enabled=excluded.enabled", (self.owner, enabled))

    def topic_record(self, category, project, topic):
        with self.tx(False) as db:
            row = db.execute(
                "SELECT id,version,normalized,expires FROM owner_memories WHERE owner=? AND category=? AND project=? AND topic=?",
                (self.owner, category, project, topic),
            ).fetchone()
            return dict(row) if row else None

    def recall_scope(self, query):
        scope = prompt_scope(query)
        if scope != "":
            return scope
        # Match exact natural names of known projects against bounded spans
        # from the owner request. A single generic word needs "project".
        all_tokens = list(word_tokens(query.casefold()))
        tokens = all_tokens[:64]
        names = {"-".join(tokens[i:i + width]) for i in range(len(tokens))
                 for width in range(2, min(5, len(tokens) - i) + 1)}
        def marked(tokens):
            names = set()
            for i, token in enumerate(tokens):
                if token == "project" or token in PROJECT_MARKERS_BN:
                    if i + 1 < len(tokens):
                        names.add(tokens[i + 1])
                    if i and token in PROJECT_MARKERS_BN:
                        names.add(tokens[i - 1])
                elif i and token in {"এর", "র"}:
                    names.add(tokens[i - 1])
            return names

        names.update(marked(tokens))
        if len(tokens) == 1:
            names.update(tokens)
        names.update(re.findall(r"\b([a-z0-9]+)[’']s\b", query.casefold()))
        names = sorted(name for name in names if IDENT.fullmatch(name))
        if not names and len(all_tokens) <= 64:
            return ""
        marks = ",".join("?" for _ in names)
        with self.tx(False) as db:
            scopes = {row[0] for row in db.execute(
                f"SELECT DISTINCT project FROM owner_memories WHERE owner=? AND project IN ({marks})",
                (self.owner, *names),
            )}
            if len(all_tokens) > len(tokens):
                # Keep the original admission window. Later mentions can veto
                # selection, never grant access to additional project records.
                known = db.execute(
                    "SELECT DISTINCT project FROM owner_memories WHERE owner=? AND project!='' LIMIT 65",
                    (self.owner,),
                ).fetchall()
                if len(known) > 64:
                    return None
                tail_tokens = all_tokens[60:]
                tail = " " + " ".join(tail_tokens) + " "
                tail_marked = marked(tail_tokens)
                for (project,) in known:
                    parts = project.split("-")
                    if project in scopes or len(parts) > 5:
                        continue
                    phrase = " ".join(parts) if len(parts) > 1 else "project " + project
                    if project in tail_marked or " " + phrase + " " in tail:
                        return None
        return next(iter(scopes)) if len(scopes) == 1 else None if scopes else ""

    def list(self):
        with self.tx(False) as db:
            return [dict(r) for r in db.execute("SELECT * FROM owner_memories WHERE owner=? ORDER BY updated DESC",(self.owner,))]

    def view(self, ident):
        with self.tx(False) as db:
            row=db.execute("SELECT * FROM owner_memories WHERE owner=? AND id=?",(self.owner,ident)).fetchone()
            if not row:
                raise ValueError("Memory not found")
            return dict(row)

    def history(self, ident, limit=30):
        if type(limit) is not int or not 1 <= limit <= 30:
            raise ValueError("Invalid history limit")
        with self.tx(False) as db:
            if not db.execute("SELECT 1 FROM owner_memories WHERE owner=? AND id=?",
                              (self.owner, ident)).fetchone():
                raise ValueError("Memory not found")
            return [dict(row) for row in db.execute(
                """SELECT operation,revision,source,time FROM memory_audit
                   WHERE owner=? AND memory=? ORDER BY id DESC LIMIT ?""", (self.owner, ident, limit))]

    def save(self, category, project, topic, content, *, confirmed=False, share=False,
             expires=KEEP_EXPIRY, ident=None, version=None, feedback=False, inferred=None, planning=None,
             via_ui=False, automatic=False):
        if confirmed is not True:
            raise ValueError("Owner confirmation required")
        if (type(share) is not bool or type(feedback) is not bool
                or (inferred is not None and type(inferred) is not bool)):
            raise ValueError("Sharing, feedback and inference require explicit boolean settings")
        if (category not in CATEGORIES or (category not in PERSONAL_TYPES and
                (category == "personal") != (project == "")) or (project and not IDENT.fullmatch(project))):
            raise ValueError("Invalid category or project")
        # Workspace IDs are UUIDv4 identifiers, which the generic token heuristic flags.
        workspace = WORKSPACE_ID.fullmatch(project)
        if automatic and (workspace or share or inferred or planning is not None):
            raise ValueError("Automatic memory must remain private")
        if workspace and share:
            raise ValueError("Workspace memory cannot be shared")
        if (not IDENT.fullmatch(topic) or SECRET.search(topic)
                or (SECRET.search(project) and not workspace)):
            raise ValueError("Invalid topic or project")
        content=validate_text(content)
        if not words(content):
            raise ValueError("Memory must contain meaningful searchable text")
        if expires is not KEEP_EXPIRY and expires is not None:
            expiry=datetime.fromisoformat(expires)
            if expiry.tzinfo is None or expiry<=datetime.now(timezone.utc):
                raise ValueError("Use a future timestamp with timezone")
            expires=expiry.astimezone(timezone.utc).isoformat()
        now=stamp()
        try:
            with self.tx() as db:
                if automatic and not self._capture_enabled(db):
                    raise ValueError("Automatic memory is disabled")
                old = None
                if ident is not None:
                    old = db.execute("SELECT source,expires,planning,share FROM owner_memories WHERE owner=? AND id=?",
                                     (self.owner, ident)).fetchone()
                if automatic and ident is not None and (not old or old["source"] != AUTO_SOURCE or old["share"]):
                    raise ValueError("Automatic revision requires a private automatic record")
                # A correction may wait for the writer lock past the original expiry.
                if automatic and old and old["expires"] and old["expires"] <= stamp():
                    raise ValueError("Expired memory requires review")
                if via_ui and old and old["planning"] is not None:
                    raise ValueError("Manage records with planning metadata through the local CLI")
                if inferred is None:
                    inferred = bool(old and old["source"] == INFERRED_SOURCE)
                if expires is KEEP_EXPIRY:
                    expires = old["expires"] if old else None
                meta = planning_metadata(old["planning"] if old else None, planning)
                if meta is not None and (category not in {"goal", "task"} or not project or share or inferred):
                    raise ValueError("Planning metadata requires a private project goal or task")
                packed = json.dumps(meta, separators=(",", ":")) if meta is not None else None
                if inferred and (category != "preference" or project or share):
                    raise ValueError("Inferred preferences must stay private and personal")
                source = INFERRED_SOURCE if inferred else "owner-cli"
                if automatic:
                    source = AUTO_SOURCE
                elif not inferred and via_ui:
                    source = "owner-ui"
                elif not inferred and feedback:
                    source = "owner-feedback"
                if workspace and not db.execute(
                        "SELECT 1 FROM security_projects WHERE id=?", (project,)
                ).fetchone():
                    raise ValueError("Unknown workspace")
                if ident is None:
                    ident=str(uuid.uuid4())
                    db.execute("""INSERT INTO owner_memories
                        (id,owner,project,category,topic,content,normalized,share,source,created,updated,expires,version,planning)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (ident,self.owner,project,category,topic,content,content.casefold(),int(share),source,
                         now,now,expires,1,packed))
                    op, revision = "create", 1
                else:
                    changed = db.execute("""UPDATE owner_memories
                        SET content=?,normalized=?,share=?,source=?,updated=?,expires=?,planning=?,version=version+1
                        WHERE owner=? AND id=? AND version=? AND category=? AND project=? AND topic=?
                        RETURNING version""",
                        (content,content.casefold(),int(share),source,now,expires,packed,self.owner,ident,
                         version,category,project,topic)).fetchone()
                    if not changed:
                        raise ValueError("Missing memory, stale version, or mismatched scope")
                    db.execute("DELETE FROM memory_terms WHERE memory=?",(ident,))
                    op, revision = "update", changed["version"]
                db.executemany("INSERT INTO memory_terms VALUES(?,?)",[(term,ident) for term in index_terms(content, topic, project)])
                self.audit(db, ("feedback_" if feedback else "") + op, 1, ident, revision, source)
            return ident
        except sqlite3.IntegrityError:
            raise ValueError("Duplicate content or conflicting topic; inspect and update the existing entry") from None

    def audit(self, db, op, count, memory=None, revision=None, source=None):
        db.execute("INSERT INTO memory_audit(owner,operation,affected,time,memory,revision,source) VALUES(?,?,?,?,?,?,?)",
                   (self.owner, op, count, stamp(), memory, revision, source))

    def delete(self, *, confirmed=False, ident=None, category=None, project=None, version=None):
        if confirmed is not True or not any((ident,category,project)):
            raise ValueError("A scoped, confirmed deletion is required")
        clauses=["owner=?"];args=[self.owner]
        for column,value in (("id",ident),("category",category),("project",project)):
            if value is not None:
                clauses.append(column+"=?");args.append(value)
        if version is not None:
            if ident is None or project is None:
                raise ValueError("Versioned deletion requires exact scope and ID")
            clauses.extend(("version=?", "planning IS NULL"))
            args.append(version)
        with self.tx() as db:
            db.execute("PRAGMA secure_delete=ON")
            count=db.execute("DELETE FROM owner_memories WHERE "+" AND ".join(clauses),args).rowcount
            self.audit(db,"delete",count)
            return count

    def search(self, query, project, limit=5, shared=False, category=None, *, ignore_scope_terms=False, exclude_planning=False, inventory=False):
        query_terms = words(query)
        if ignore_scope_terms:
            query_terms -= words(project)
        terms = sorted(query_terms)[:64]
        typed_recall = not query.strip() and (category in RECALL_CUES or inventory)
        if ((not terms and not typed_recall) or not 1 <= limit <= 30
                or (shared and WORKSPACE_ID.fullmatch(project))):
            return []
        marks = ",".join("?" for _ in terms)
        scope = "owner=? AND project=? AND (expires IS NULL OR expires>?)"
        args = [self.owner, project, stamp()]
        if shared:
            # Defense in depth for inconsistent rows and unrecognized provenance.
            scope += " AND share=1 AND planning IS NULL AND source IN ('owner-cli','owner-feedback','owner-ui')"
        if exclude_planning:
            scope += " AND planning IS NULL"
        if category:
            scope += " AND category=?"
            args.append(category)
        with self.tx(False) as db:
            if typed_recall:
                # A run of recent notes must not evict the canonical profile
                # before a private project summary reaches the packing budget.
                order = "updated DESC,id"
                if inventory and project and not shared:
                    order = "(category='project' AND topic='project-context') DESC," + order
                return [dict(row) for row in db.execute(
                    "SELECT * FROM owner_memories WHERE " + scope + " ORDER BY " + order + " LIMIT ?",
                    (*args, limit))]
            literal = [dict(row) for row in db.execute(
                f"""SELECT m.*,count(*) AS relevance FROM memory_terms t JOIN owner_memories m ON m.id=t.memory
                    WHERE t.term IN ({marks}) AND {scope}
                    GROUP BY m.id ORDER BY relevance DESC, updated DESC, m.id LIMIT ?""",
                (*terms, *args, min(CANDIDATES, 4 * limit)))]
            if self.embedder is None:
                return literal[:limit]
            recent = [dict(row) for row in db.execute(
                "SELECT * FROM owner_memories WHERE " + scope + " ORDER BY updated DESC,id LIMIT ?",
                (*args, CANDIDATES))]
        candidates = {row["id"]: row | {"relevance": 0} for row in recent}
        candidates.update((row["id"], row) for row in literal)
        ordered = list(dict.fromkeys([*(row["id"] for row in literal), *candidates]))[:CANDIDATES]
        scores = semantic_scores(self.embedder, query, (candidates[ident] for ident in ordered),
                                 lambda row: row["content"], self.minimum)
        ranks = fused_ranks((row["id"] for row in literal), scores)
        selected = sorted(ranks, key=ranks.get, reverse=True)[:limit]
        return [candidates[ident] | ({"similarity": round(scores[ident], 3)} if ident in scores else {})
                for ident in selected]

    def context(self,query,history,limit,budget, *, shared=True, scope=KEEP_EXPIRY):
        start=time.monotonic()
        personal_inventory = not shared and fold_intent(query).rstrip(".!?।") == "me"
        project = "" if personal_inventory else self.recall_scope(query) if scope is KEEP_EXPIRY else scope
        if project is None or WORKSPACE_ID.fullmatch(project):
            return ""
        query = re.sub(PROJECT_SCOPE, " ", query, flags=re.I)
        if project == "my_agent":
            query = re.sub(r"\bmy_agent\b", " ", query, flags=re.I)
        if not 1 <= limit <= 30:
            return ""
        cue = fold_intent(query).lstrip("¿¡").rstrip(".!?।")
        inventory = personal_inventory
        if project:
            name = r"[-_\s]+".join(map(re.escape, re.split(r"[-_]+", project)))
            inventory = not shared and (
                not cue.strip() or re.fullmatch(r"(?:project )?" + name, cue) is not None)
            cue = re.sub(r"\s+for (?:project )?" + name + "$", "", cue)
        category = RECALL_CATEGORY.get(cue)
        rows = self.search("" if category or inventory else query, project, min(30, 2 * limit),
                           shared=shared, category=category, ignore_scope_terms=True, exclude_planning=True, inventory=inventory)
        seen={" ".join(r["text"].casefold().split()) for r in history}
        query_terms = words(query) - words(project)
        topics = Counter(row["topic"] for row in rows)
        covered = set()
        entries=[]
        for row in rows:
            if row["normalized"] in seen:
                continue
            topic_terms = words(row["topic"].replace("-", " "))
            matches = query_terms & (words(row["content"]) | topic_terms)
            # Drop a body-only singleton only after stronger packed evidence
            # covers its sole term. Keep novel terms, topic-level matches,
            # semantic matches, owner corrections and same-topic disagreements.
            if (len(matches) == 1 and matches <= covered and matches.isdisjoint(topic_terms)
                    and "similarity" not in row and row["source"] != "owner-feedback"
                    and topics[row["topic"]] == 1):
                continue
            entry = memory_excerpt(row)
            if json_bytes(entries + [entry]) <= budget:
                entries.append(entry)
                if len(matches) >= 2:
                    covered.update(matches)
                if len(entries) == limit:
                    break
        logging.getLogger(__name__).info("Memory lookup rows=%d elapsed_ms=%.3f",len(entries),(time.monotonic()-start)*1000)
        return json.dumps(entries,ensure_ascii=False) if entries else ""
