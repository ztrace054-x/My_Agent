"""Owner-approved local documents and quoted lexical retrieval."""
import hashlib
import json
import logging
import time
import re
import stat
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .memory import stamp, words

ALIASES = {"throttling": ("rate", "limits"), "throttle": ("rate", "limits"),
           "restoration": ("restore", "recovery"), "snapshots": ("snapshot",),
           "cursors": ("cursor",)}
QUERY_FILLER = {"does", "can", "could", "would", "which", "where", "when", "explain", "works"}

SECRET = re.compile(r"(?im)(?:^|[\s])(?:\w*api[_ -]?key|password|access[_ -]?token|client[_ -]?secret)\s*[:=]\s*[^\s]{4,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AIza[\w-]{20}|(?:sk-|gh[pousr]_|github_pat_|AKIA)[A-Za-z0-9_-]{12,}|bearer\s+[A-Za-z0-9._-]{12,}|://[^\s/]+:[^\s/]+@")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS knowledge_documents (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL UNIQUE,
      url TEXT, version TEXT, digest TEXT NOT NULL UNIQUE, share INTEGER NOT NULL,
      updated TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS knowledge_chunks (
      id INTEGER PRIMARY KEY, document TEXT NOT NULL REFERENCES knowledge_documents(id)
      ON DELETE CASCADE, ordinal INTEGER NOT NULL, heading TEXT, body TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS knowledge_chunk_parent ON knowledge_chunks(document)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_index USING fts5(body, heading, content='knowledge_chunks', content_rowid='id')",
    """CREATE TRIGGER IF NOT EXISTS knowledge_insert AFTER INSERT ON knowledge_chunks BEGIN
      INSERT INTO knowledge_index(rowid,body,heading) VALUES(new.id,new.body,new.heading); END""",
    """CREATE TRIGGER IF NOT EXISTS knowledge_delete AFTER DELETE ON knowledge_chunks BEGIN
      INSERT INTO knowledge_index(knowledge_index,rowid,body,heading)
      VALUES('delete',old.id,old.body,old.heading); END""",
)


def chunks(text):
    heading = None
    for section in re.split(r"(?m)(?=^#{1,6} +)", text):
        if section.startswith("#"):
            title, _, section = section.partition("\n")
            heading = title.lstrip("# ").strip()
        body = section.strip()
        while body:
            end = len(body)
            if end > 900:
                end = body.rfind(" ", 450, 900)
                if end < 0:
                    end = 900
            yield heading, body[:end]
            body = body[end:].lstrip()


class Knowledge:
    def __init__(self, tx):
        self.tx = tx

    def ingest(self, path, *, approve=False, share=False, replace=False, version=None, url=None):
        if approve is not True:
            raise ValueError("Explicit ingestion approval required")
        path = Path(path).resolve()
        if path.suffix.lower() not in {".txt", ".md", ".json"} or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("Select a regular TXT, Markdown or JSON file")
        with path.open("rb") as stream:
            raw = stream.read(512001)
        if len(raw) > 512000:
            raise ValueError("Document exceeds 512 KB")
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
        if path.suffix.lower() == ".json":
            json.loads(text)
        if url:
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError("Provide a public HTTP(S) source URL without parameters")
        metadata = str(path) + (version or "") + (url or "")
        if SECRET.search(text) or SECRET.search(metadata) or any(ord(c)<32 and c not in "\t\n" for c in text):
            raise ValueError("Document or metadata may contain credentials or invalid controls")
        data = list(chunks(text))
        if not data:
            raise ValueError("Document contains no indexable text")
        digest = hashlib.sha256(raw).hexdigest()
        with self.tx() as db:
            old = db.execute("SELECT id FROM knowledge_documents WHERE source=?", (str(path),)).fetchone()
            if old and not replace:
                raise ValueError("Source already registered. Explicit replacement required.")
            ident = old["id"] if old else str(uuid.uuid4())
            if db.execute("SELECT 1 FROM knowledge_documents WHERE digest=? AND id<>?", (digest, ident)).fetchone():
                raise ValueError("Duplicate document bytes")
            if old:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM knowledge_documents WHERE id=?", (ident,))
            db.execute("INSERT INTO knowledge_documents VALUES(?,?,?,?,?,?,?,?)",
                       (ident,path.name,str(path),url,version,digest,int(share),stamp()))
            db.executemany("INSERT INTO knowledge_chunks(document,ordinal,heading,body) VALUES(?,?,?,?)",
                           [(ident,i,heading,body) for i,(heading,body) in enumerate(data,1)])
        return ident

    def list(self):
        with self.tx(False) as db:
            return [dict(row) for row in db.execute("SELECT * FROM knowledge_documents ORDER BY name,id")]

    def delete(self, ident, *, approve=False):
        if approve is not True:
            raise ValueError("Explicit deletion approval required")
        with self.tx() as db:
            db.execute("PRAGMA secure_delete=ON")
            return db.execute("DELETE FROM knowledge_documents WHERE id=?", (ident,)).rowcount

    def search(self, query, limit=4, *, shared=False, document=None):
        if not 1 <= limit <= 20:
            raise ValueError("Limit must be between 1 and 20")
        terms = sorted(words(query) - QUERY_FILLER)[:16]
        groups = [{term, *ALIASES.get(term, ())} for term in terms]
        expanded = sorted(set().union(*groups))
        if not terms:
            return []
        # Quote every term so document queries cannot introduce FTS operators.
        expression = " OR ".join(f'"{term}"' for term in expanded)
        with self.tx(False) as db:
            rows = db.execute("""SELECT d.id AS document, d.name,d.url,d.version,c.id AS chunk_id,c.ordinal,c.heading,c.body
                FROM knowledge_index JOIN knowledge_chunks c ON c.id=knowledge_index.rowid
                JOIN knowledge_documents d ON d.id=c.document
                WHERE knowledge_index MATCH ? AND (?=0 OR d.share=1) AND (? IS NULL OR d.id=?)
                ORDER BY bm25(knowledge_index),c.id LIMIT 120""",
                (expression,int(shared),document,document))
            ranked = []
            seen = set()
            for row in rows:
                key = " ".join(row["body"].casefold().split())
                if key in seen:
                    continue
                tokens = words(row["body"] + " " + (row["heading"] or ""))
                score = sum(bool(group & tokens) for group in groups)
                literal = len(tokens.intersection(terms))
                if score >= min(2, len(groups)):
                    ranked.append((score, literal, dict(row)))
                    seen.add(key)
            ranked.sort(key=lambda item: item[:2], reverse=True)
            return [item[2] for item in ranked[:limit]]

    def context(self, query, limit=4, budget=3200):
        started = time.monotonic()
        data = []
        for row in self.search(query,limit,shared=True):
            row["citation"] = f"K{len(data)+1}"
            if len(json.dumps(data+[row],ensure_ascii=False)) <= budget:
                data.append(row)
        payload = json.dumps(data,ensure_ascii=False)
        logging.getLogger(__name__).info("Knowledge lookup chunks=%d chars=%d elapsed_ms=%.3f",
                                        len(data), len(payload), (time.monotonic()-started)*1000)
        return payload
