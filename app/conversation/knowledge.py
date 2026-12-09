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

from . import knowledge_packs
from .memory import stamp, words
from .documents import FORMATS, MAX_TEXT, extract
from .retrieval import (CANDIDATES, compact_evidence, compact_span, configured, excerpt, fused_ranks,
                        pack_evidence, semantic_scores)
from .tokenizer import word_tokens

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
    """CREATE TABLE IF NOT EXISTS knowledge_pack_retirements (
      document TEXT NOT NULL PRIMARY KEY REFERENCES knowledge_documents(id) ON DELETE CASCADE,
      retired_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS knowledge_chunk_parent ON knowledge_chunks(document)",
    "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_index USING fts5(body, heading, content='knowledge_chunks', content_rowid='id')",
    """CREATE TRIGGER IF NOT EXISTS knowledge_insert AFTER INSERT ON knowledge_chunks BEGIN
      INSERT INTO knowledge_index(rowid,body,heading) VALUES(new.id,new.body,new.heading); END""",
    """CREATE TRIGGER IF NOT EXISTS knowledge_delete AFTER DELETE ON knowledge_chunks BEGIN
      INSERT INTO knowledge_index(knowledge_index,rowid,body,heading)
      VALUES('delete',old.id,old.body,old.heading); END""",
)


PACK_SOURCE = "sora-pack:"
PACK_MATCH = ("source", "digest", "version", "url")


def pack_catalog():
    """Resolve the current local release without failing unrelated document reads."""
    try:
        return knowledge_packs.catalog()
    except (OSError, ValueError):
        return {}


def pack_identity(entry):
    return (PACK_SOURCE + entry["id"], entry["sha256"],
            knowledge_packs.indexed_version(entry), entry["url"])


def pack_state(row, catalog):
    if row["retired_at"] is not None:
        return "retired"
    entry = catalog.get(row["source"][len(PACK_SOURCE):])
    if entry is None:
        return "unavailable"
    if tuple(row[k] for k in PACK_MATCH) != pack_identity(entry):
        return "superseded"
    return "current" if entry["freshness"] == "reviewed" else entry["freshness"]


def retirement_snapshot(row):
    fields = ("id", *PACK_MATCH, "share", "updated", "retired_at")
    return hashlib.sha256(json.dumps([row[key] for key in fields],
                                    ensure_ascii=False).encode()).hexdigest()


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
    def __init__(self, tx, *, embedder=..., minimum=None, rerank=None):
        self.tx = tx
        default, threshold, diversity = configured()
        self.embedder = default if embedder is ... else embedder
        self.minimum = threshold if minimum is None else minimum
        self.rerank = diversity if rerank is None else rerank
        if not 0 < self.minimum <= 1:
            raise ValueError("Invalid relevance threshold")

    def ingest(self, path, *, approve=False, share=False, replace=False, version=None, url=None):
        if approve is not True:
            raise ValueError("Explicit ingestion approval required")
        path = Path(path).resolve()
        extension = path.suffix.lower()
        if extension not in FORMATS or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("Select a supported regular document")
        with path.open("rb") as stream:
            raw = stream.read(MAX_TEXT + 1)
        return self._index(path.name, str(path), raw, share=share, replace=replace, version=version, url=url)

    def ingest_pack(self, ident, *, approve=False, share=False, replace=False, expected_sha256=None):
        if approve is not True:
            raise ValueError("Explicit ingestion approval required")
        if type(share) is not bool or type(replace) is not bool:
            raise ValueError("Sharing and replacement require explicit boolean settings")
        entry, raw = knowledge_packs.load(ident)
        if expected_sha256 is not None and expected_sha256 != entry["sha256"]:
            raise ValueError("Knowledge pack preview changed")
        return self._index(f"SORA-reference-{ident}.md", f"sora-pack:{ident}", raw,
                           share=share, replace=replace, version=knowledge_packs.indexed_version(entry),
                           url=entry["url"])

    def ingest_upload(self, name, raw, *, approve=False, share=False):
        if approve is not True:
            raise ValueError("Explicit ingestion approval required")
        return self._index(name, f"upload:{uuid.uuid4()}", raw, share=share)

    def _index(self, name, source, raw, *, share, replace=False, version=None, url=None):
        if type(share) is not bool:
            raise ValueError("Sharing requires an explicit boolean setting")
        extension = Path(name).suffix.lower()
        if extension not in FORMATS:
            raise ValueError("Select a supported document")
        if len(raw) > MAX_TEXT:
            raise ValueError("Document exceeds 512 KB")
        managed = source.startswith(PACK_SOURCE)
        data = self._prepare(raw, extension)
        if url:
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError("Provide a public HTTP(S) source URL without parameters")
        metadata = source + ("\n" + name if source.startswith("upload:") else "") + (version or "") + (url or "")
        if SECRET.search(metadata):
            raise ValueError("Document or metadata may contain credentials or invalid controls")
        digest = hashlib.sha256(raw).hexdigest()
        with self.tx() as db:
            old = db.execute("""SELECT d.*, r.retired_at FROM knowledge_documents d
                LEFT JOIN knowledge_pack_retirements r ON r.document=d.id WHERE d.source=?""",
                (source,)).fetchone()
            if old and not replace:
                raise ValueError("Source already registered. Explicit replacement required.")
            ident = old["id"] if old else str(uuid.uuid4())
            if managed and old and old["digest"] == digest:
                # A reviewed metadata or sharing change need not touch chunk text or FTS.
                previous_metadata = tuple(old[k] for k in ("name", "version", "url", "share"))
                if (name, version, url, share) != previous_metadata or old["retired_at"]:
                    db.execute("""UPDATE knowledge_documents SET name=?,version=?,url=?,share=?,updated=?
                        WHERE id=?""", (name, version, url, int(share), stamp(), ident))
                if old["retired_at"]:
                    db.execute("DELETE FROM knowledge_pack_retirements WHERE document=?", (ident,))
                return ident
            if db.execute("SELECT 1 FROM knowledge_documents WHERE digest=? AND id<>?", (digest, ident)).fetchone():
                raise ValueError("Duplicate document bytes")
            if old and not managed:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM knowledge_documents WHERE id=?", (ident,))
            if old and managed:
                # Allocate new chunk ids while old ones still exist, so a
                # prior citation can't resolve to replacement text.
                previous_max = db.execute("SELECT max(id) FROM knowledge_chunks WHERE document=?", (ident,)).fetchone()[0]
                db.execute("""UPDATE knowledge_documents SET name=?,url=?,version=?,digest=?,share=?,updated=?
                    WHERE id=?""", (name, url, version, digest, int(share), stamp(), ident))
            else:
                db.execute("INSERT INTO knowledge_documents VALUES(?,?,?,?,?,?,?,?)",
                           (ident, name, source, url, version, digest, int(share), stamp()))
            db.executemany("INSERT INTO knowledge_chunks(document,ordinal,heading,body) VALUES(?,?,?,?)",
                           [(ident, i, heading, body) for i, (heading, body) in enumerate(data, 1)])
            if old and managed:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("DELETE FROM knowledge_chunks WHERE document=? AND id<=?", (ident, previous_max))
                if old["retired_at"]:
                    db.execute("DELETE FROM knowledge_pack_retirements WHERE document=?", (ident,))
        return ident

    @staticmethod
    def _prepare(raw, extension):
        text = extract(raw, extension)
        if SECRET.search(text) or any(ord(c) < 32 and c not in "\t\n" for c in text):
            raise ValueError("Document or metadata may contain credentials or invalid controls")
        data = list(chunks(text))
        if not data:
            raise ValueError("Document contains no indexable text")
        return data

    def list(self):
        with self.tx(False) as db:
            rows = [dict(row) for row in db.execute("""SELECT d.*, r.retired_at
                FROM knowledge_documents d LEFT JOIN knowledge_pack_retirements r ON r.document=d.id
                ORDER BY d.name,d.id""")]
        catalog = pack_catalog() if any(row["source"].startswith(PACK_SOURCE) for row in rows) else {}
        for row in rows:
            if row["source"].startswith(PACK_SOURCE):
                row["lifecycle"] = pack_state(row, catalog)
                if row["retired_at"] is None:
                    row["retirement_snapshot"] = retirement_snapshot(row)
            else:
                row.pop("retired_at")
        return rows

    def retire_pack(self, ident, *, approve=False, expected_snapshot=None):
        if approve is not True:
            raise ValueError("Explicit retirement approval required")
        with self.tx() as db:
            row = db.execute("""SELECT d.*, r.retired_at FROM knowledge_documents d
                LEFT JOIN knowledge_pack_retirements r ON r.document=d.id
                WHERE d.id=? AND d.source GLOB 'sora-pack:*'""", (ident,)).fetchone()
            if row is None or row["retired_at"] is not None or expected_snapshot != retirement_snapshot(row):
                raise ValueError("Missing, retired, or changed knowledge pack snapshot")
            at = stamp()
            db.execute("INSERT INTO knowledge_pack_retirements VALUES(?,?)", (ident, at))
            db.execute("UPDATE knowledge_documents SET share=0,updated=? WHERE id=?", (at, ident))
        return {"id": ident, "retired_at": at}

    def delete(self, ident, *, approve=False):
        if approve is not True:
            raise ValueError("Explicit deletion approval required")
        with self.tx() as db:
            db.execute("PRAGMA secure_delete=ON")
            return db.execute("DELETE FROM knowledge_documents WHERE id=?", (ident,)).rowcount

    def search(self, query, limit=4, *, shared=False, document=None, bundled_only=False):
        if not 1 <= limit <= 20:
            raise ValueError("Limit must be between 1 and 20")
        terms = sorted(words(query) - QUERY_FILLER)[:16]
        groups = [{term, *ALIASES.get(term, ())} for term in terms]
        expanded = sorted(set().union(*groups))
        if not terms:
            return []
        # Quote every term so document queries cannot introduce FTS operators.
        expression = " OR ".join(f'"{term}"' for term in expanded)
        projection = """SELECT d.id AS document,d.name,d.url,d.version,d.updated,c.id,c.ordinal,c.heading,c.body"""
        scope = " AND (?=0 OR d.share=1) AND (? IS NULL OR d.id=?)"
        if bundled_only:
            scope += " AND d.source GLOB 'sora-pack:*'"
        args = (int(shared), document, document)
        # Check the catalog at most once per search, and only if this query
        # encounters a managed pack. Apply the same filter before both limits.
        current = None

        def current_pack(source, digest, version, url):
            nonlocal current
            if current is None:
                current = {pack_identity(entry) for entry in pack_catalog().values()
                           if entry["freshness"] == "reviewed"}
            return int((source, digest, version, url) in current)

        scope += """ AND CASE WHEN d.source GLOB 'sora-pack:*' THEN
            NOT EXISTS(SELECT 1 FROM knowledge_pack_retirements r WHERE r.document=d.id)
            AND sora_current_pack(d.source,d.digest,d.version,d.url)
            ELSE 1 END"""
        with self.tx(False) as db:
            db.create_function("sora_current_pack", 4, current_pack, deterministic=True)
            lexical = list(db.execute(projection + """
                FROM knowledge_index JOIN knowledge_chunks c ON c.id=knowledge_index.rowid
                JOIN knowledge_documents d ON d.id=c.document WHERE knowledge_index MATCH ?""" + scope
                + " ORDER BY bm25(knowledge_index),d.updated DESC,c.id LIMIT 120", (expression, *args)))
            ranked = {}
            for row in lexical:
                tokens = words(row["body"] + " " + (row["heading"] or ""))
                coverage = sum(bool(group & tokens) for group in groups)
                if coverage >= min(2, len(groups)):
                    ranked[row["id"]] = (coverage, len(tokens.intersection(terms)), row)
            candidates = list(lexical)
            if self.embedder is not None:
                candidates.extend(db.execute(projection + """
                    FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document WHERE 1=1"""
                    + scope + " ORDER BY d.updated DESC,c.id DESC LIMIT ?", (*args, CANDIDATES)))
        candidates = list({row["id"]: row for row in candidates}.values())[:CANDIDATES]
        scores = semantic_scores(self.embedder, query, candidates,
                                 lambda row: row["body"] + " " + (row["heading"] or ""), self.minimum)

        literal = sorted(ranked, key=lambda ident: ranked[ident][:2], reverse=True)
        # Only break ties between complete literal matches to the same query.
        # Keep candidate eligibility, partial/alias matches and semantic scoring intact.
        exact_count = len(terms)
        if exact_count >= 3:
            full_count = sum(entry[1] == exact_count for entry in ranked.values())
            if full_count > 1:
                exact_terms = set(terms)

                def proximity(ident):
                    row = ranked[ident][2]
                    return min(compact_span(word_tokens(text.casefold()), exact_terms)
                               for text in (row["body"], row["heading"] or ""))

                literal[:full_count] = sorted(literal[:full_count], key=proximity)
        ranks = fused_ranks(literal, scores)
        options = [row for row in candidates if row["id"] in ranks]
        options.sort(key=lambda row: ranks[row["id"]], reverse=True)
        if self.rerank:
            seen_docs = set()
            def repeated(row):
                document = row["document"]
                seen = document in seen_docs
                seen_docs.add(document)
                return seen
            options.sort(key=repeated)
        output, seen = [], set()
        for row in options:
            body = " ".join(row["body"].casefold().split())
            if body in seen:
                continue
            seen.add(body)
            item = dict(row)
            item["chunk_id"] = item.pop("id")
            item["format"] = Path(item["name"]).suffix.lower().lstrip(".")
            item["match"] = ("hybrid" if row["id"] in ranked and row["id"] in scores
                             else "keyword" if row["id"] in ranked else "semantic")
            if row["id"] in scores:
                item["similarity"] = round(scores[row["id"]], 3)
            output.append(item)
            if len(output) == limit:
                break
        return output

    def context(self, query, limit=4, budget=3200, *, compact=False, bundled_only=False):
        started = time.monotonic()
        terms = words(query) - QUERY_FILLER
        candidates = []
        filters = {"bundled_only": True} if bundled_only else {}
        for row in self.search(query, limit, shared=True, **filters):
            body, start, end = excerpt(row["body"], terms, 720)
            if not body:
                continue
            if body != row["body"]:
                row.update(body=body, excerpt_start=start, excerpt_end=end)
            candidates.append(row)
        data = pack_evidence(candidates, limit, budget)
        if compact:
            data = [compact_evidence(row, terms) for row in data]
        payload = json.dumps(data, ensure_ascii=False)
        logging.getLogger(__name__).info("Knowledge lookup chunks=%d bytes=%d elapsed_ms=%.3f",
                                        len(data), len(payload.encode("utf-8")),
                                        (time.monotonic()-started)*1000)
        return payload
