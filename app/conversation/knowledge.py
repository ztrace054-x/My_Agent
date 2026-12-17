"""Owner-approved local documents and quoted lexical retrieval."""
import hashlib
import json
import logging
import time
import re
import sqlite3
import stat
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import knowledge_packs, source_links
from .memory import stamp, words
from .documents import FORMATS, LINE_MAPPED_CODE, MAX_TEXT, extract
from .retrieval import (CANDIDATES, SOURCE_PREFIX, SOURCE_SUFFIX, applicability_spans, compact_evidence, compact_span, configured,
                        evidence_window, fused_ranks, json_bytes, pack_evidence, preserves_applicability, semantic_scores,
                        slice_evidence)
from .tokenizer import word_tokens

ALIASES = {"throttling": ("rate", "limits"), "throttle": ("rate", "limits"),
           "restoration": ("restore", "recovery"), "snapshots": ("snapshot",),
           "cursors": ("cursor",)}
QUERY_FILLER = {"does", "can", "could", "would", "which", "where", "when", "explain", "works"}

# Explicit identifier pairs are opt-in by query shape. These patterns recognize
# literal declaration candidates, not calls, binding, imports or dependencies.
IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]{0,79}"
SYMBOL_PAIR = re.compile(rf"(?:explain[ \t]+)?({IDENTIFIER})[ \t]+(?:and[ \t]+)?({IDENTIFIER})[?.]?")
DECLARATION = {
    ".py": re.compile(rf"(?m)^[ \t]*(?:(?:async[ \t]+)?def[ \t]+({IDENTIFIER})[ \t]*\(|({IDENTIFIER})[ \t]*=(?!=))"),
    ".js": re.compile(rf"(?m)^[ \t]*(?:export[ \t]+)?(?:(?:async[ \t]+)?function[ \t]+({IDENTIFIER})[ \t]*\(|(?:const|let)[ \t]+({IDENTIFIER})[ \t]*=)"),
    ".ts": re.compile(rf"(?m)^[ \t]*(?:export[ \t]+)?(?:(?:async[ \t]+)?function[ \t]+({IDENTIFIER})[ \t]*\(|(?:const|let)[ \t]+({IDENTIFIER})[ \t]*[:=])"),
}


def declared_names(body, suffix, edges):
    # The first visible line is not reliable when its original prefix was lost.
    if edges is None or edges & SOURCE_PREFIX:
        body = body.partition("\n")[2]
    if edges is None or edges & SOURCE_SUFFIX:
        body = body.rstrip("\r\n").rpartition("\n")[0]
    return {first or second for first, second in DECLARATION[suffix].findall(body)}


def named_companion(names, anchor, lexical, ranks, output):
    suffix = Path(anchor["name"]).suffix.lower()
    if (len(names) != 2 or suffix not in DECLARATION or "source_line_start" not in anchor
            or len(lexical) >= 120):
        return None
    # The primary excerpt must explicitly mention both names and declare one.
    if not all(re.search(rf"(?<![\w$]){re.escape(name)}(?![\w$])", anchor["body"]) for name in names):
        return None
    missing = names - declared_names(anchor["body"], suffix, anchor.get("source_line_edges"))
    if len(missing) != 1:
        return None
    name = next(iter(missing))
    matches = []
    for row in lexical:
        if (row["managed"] or row["source_line_start"] is None
                or row["version"] != anchor["version"] or Path(row["name"]).suffix.lower() != suffix
                or name not in declared_names(row["body"], suffix, row["source_line_edges"])):
            continue
        matches.append(row)
    if len(matches) != 1 or matches[0]["id"] in ranks:
        return None
    # Never append a second copy of a chunk already selected by normal search.
    if any(item["chunk_id"] == matches[0]["id"] for item in output):
        return None
    return matches[0], name


def search_result(row, ranked, scores):
    item = dict(row)
    item.pop("managed")
    if item["source_line_start"] is None:
        item.pop("source_line_start")
        item.pop("source_sha256")
    if item["source_line_edges"] is None or "source_line_start" not in item:
        item.pop("source_line_edges")
    item["chunk_id"] = item.pop("id")
    item["format"] = Path(item["name"]).suffix.lower().lstrip(".")
    item["match"] = ("hybrid" if row["id"] in ranked and row["id"] in scores
                     else "keyword" if row["id"] in ranked else "semantic")
    if row["id"] in scores:
        item["similarity"] = round(scores[row["id"]], 3)
    return item


SECRET = re.compile(r"(?im)(?:^|[\s])(?:\w*api[_ -]?key|password|access[_ -]?token|client[_ -]?secret)\s*[:=]\s*[^\s]{4,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AIza[\w-]{20}|(?:sk-|gh[pousr]_|github_pat_|AKIA)[A-Za-z0-9_-]{12,}|bearer\s+[A-Za-z0-9._-]{12,}|://[^\s/]+:[^\s/]+@")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS knowledge_documents (
      id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL UNIQUE,
      url TEXT, version TEXT, digest TEXT NOT NULL UNIQUE, share INTEGER NOT NULL,
      updated TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS knowledge_chunks (
      id INTEGER PRIMARY KEY, document TEXT NOT NULL REFERENCES knowledge_documents(id)
      ON DELETE CASCADE, ordinal INTEGER NOT NULL, heading TEXT, body TEXT NOT NULL,
      source_line_start INTEGER CHECK(source_line_start >= 1),
      source_line_edges INTEGER CHECK(source_line_edges BETWEEN 0 AND 3))""",
    """CREATE TABLE IF NOT EXISTS knowledge_source_bindings (
      document TEXT PRIMARY KEY NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
      digest TEXT NOT NULL, project TEXT NOT NULL, edition TEXT NOT NULL,
      logical_path TEXT NOT NULL, revision TEXT NOT NULL,
      UNIQUE(project, edition, logical_path))""",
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


# Collapse only explicit attributions repeating a complete matching statement.
# A different document ID alone says nothing about independent verification.
ATTRIBUTED = re.compile(
    r"(?:(?:the )?(manual|guide|report|specification) (?:notes|states|says) that "
    r"|(?:our )?summary of (?:the )?(manual|guide|report|specification):\s+"
    r"|according to (?:the )?(manual|guide|report|specification),\s+)(?:the )?(.+)", re.I
)


def distinct_statements(rows):
    def restatement(row):
        match = ATTRIBUTED.fullmatch(row["body"].strip())
        if not match:
            return False
        kind = next(value for value in match.groups()[:3] if value).lower()
        statement = match[4].strip()
        return any(other["document"] != row["document"]
                   and kind in word_tokens(Path(other["name"]).stem.lower().replace("_", " "))
                   and other["body"].strip() == statement for other in rows)

    return [row for row in rows if not restatement(row)]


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


def source_chunks(text):
    """Keep literal code spans and map each start to the LF-normalized file."""
    start, line = 0, 1
    while start < len(text):
        end = min(start + 900, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + 450, end)
            if boundary >= 0:
                end = boundary + 1
        body = text[start:end]
        if body.strip():
            prefix = start > 0 and text[start - 1] != "\n"
            suffix = end < len(text) and text[end - 1] != "\n" and text[end] != "\n"
            yield None, body, line, SOURCE_PREFIX * prefix | SOURCE_SUFFIX * suffix
        line += body.count("\n")
        start = end


# Read-only comparison recipes. No instructions from documents are executed.
# Each step names a required reviewed source, a lookup, and an advisory check.
GUIDES = {
    "QueueFull and stream stalls": (
        ("queue", "asyncio QueueFull", "Reproduce a full queue with a paused consumer. Decide whether to wait or reject."),
        ("drain", "stream drain", "Resume writes on drain. Check chunk order and count with a slow consumer.")),
    "TimeoutExpired investigation": (
        ("deadline", "subprocess timeout", "Separate child termination from descendant completion."),
        ("timer", "monotonic deadline", "Measure elapsed time against a single deadline across steps.")),
    "Review a SQLite write path": (
        ("binding", "sqlite3 parameters", "Check that data values are bound independently of SQL structure."),
        ("sqlite", "sqlite3 autocommit", "Verify a committed row and a rolled-back row from a separate connection.")),
    "Check an MCP resource client": (
        ("mcp-init", "MCP handshake", "Compare offered capabilities with the selected protocol version."),
        ("cursor", "MCP pagination", "Bound listing and handle an absent or repeated cursor."),
        ("resources", "MCP resource URI", "Match the returned URI to the approved resource.")),
    "Cancellation across UI and MCP": (
        ("abort", "JavaScript cancellation", "Check whether the operation observes the abort signal."),
        ("mcp-cancel", "MCP cancellation", "Match the original request ID and ignore a late result.")),
    "Investigate a hanging test": (
        ("hangs", "Python traceback", "Collect a timed traceback while keeping its destination open."),
        ("fixture", "unittest cleanup", "Verify cleanup still runs after a partially failed setup.")),
    "Compare JavaScript and Python payload limits": (
        ("bytes", "JavaScript bytes", "Measure the serialized UTF-8 payload with multilingual samples."),
        ("limits", "JSON decoding", "Reject oversized input before parsing. Check both sides of the boundary.")),
    "Review session handoff privacy": (
        ("memory", "agent history", "Check session boundaries with an isolated marker."),
        ("handoffs", "handoff history", "Inspect forwarded history after filtering."),
        ("guard", "agent tripwire", "Keep authorization ahead of concurrent checks.")),
    "Investigate memory growth": (
        ("trace", "allocation snapshots", "Compare repeated workloads after warmup."),
        ("cache", "cache eviction", "Inspect cache occupancy and test eviction at the configured limit.")),
    "Review a destination policy offline": (
        ("url", "URL validation", "Evaluate local URL fixtures against allowed components."),
        ("tls", "TLS hostname", "Check the intended identity and trust policy without network traffic.")),
    "Plan a file replacement": (
        ("digest", "binary digest", "Compare staged bytes with a separately trusted digest."),
        ("rename", "atomic replacement", "Check the filesystem boundary and verify the result separately.")),
    "Check agent evidence budgets": (
        ("rag", "retrieval embeddings", "Compare the quoted passage with its source and allow missing evidence."),
        ("turns", "agent loop", "Report the incomplete steps if the turn budget runs out.")),
}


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

    def sync_packs(self, ids, *, approve=False, snapshot=None):
        """Preview or apply selected local packs. Each committed document is a checkpoint."""
        catalog = knowledge_packs.catalog()
        selected = sorted(set(ids))
        if not selected or set(selected) - catalog.keys():
            raise ValueError("Select known knowledge packs")
        indexed = {r["source"]: r for r in self.list() if "lifecycle" in r}
        plan = []
        for key in selected:
            entry = catalog[key]
            old = indexed.get(PACK_SOURCE + key)
            state = pack_state(old, catalog) if old else "new"
            if state != "retired" and entry["freshness"] != "reviewed":
                state = entry["freshness"]
            plan.append({"id": key, "state": state, "url": entry["url"],
                         "version": knowledge_packs.indexed_version(entry), "sha256": entry["sha256"],
                         "previous": retirement_snapshot(old) if old else None,
                         "action": "index-local" if state in {"new", "superseded"} else "skip"})
        digest = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()
        if approve is False and snapshot is None:
            return {"snapshot": digest, "plan": plan}
        if approve is not True or snapshot != digest:
            raise ValueError("Pack sync needs approval for the current preview")
        results = []
        for item in plan:
            key = item["id"]
            status = item["state"]
            if item["action"] == "index-local":
                try:
                    raw = knowledge_packs.read_reviewed(catalog[key])
                    self._index(f"SORA-reference-{key}.md", PACK_SOURCE + key, raw,
                                share=False, replace=item["previous"] is not None,
                                version=item["version"], url=item["url"],
                                expected_previous=item["previous"])
                    status = "indexed-local"
                except (ValueError, OSError, sqlite3.Error) as exc:
                    status = "failed-" + type(exc).__name__
            results.append({"id": key, "status": status})
        return {"results": results, "failed": sum(r["status"].startswith("failed-") for r in results)}

    def ingest_upload(self, name, raw, *, approve=False, share=False):
        if approve is not True:
            raise ValueError("Explicit ingestion approval required")
        return self._index(name, f"upload:{uuid.uuid4()}", raw, share=share)

    def _index(self, name, source, raw, *, share, replace=False, version=None, url=None,
               expected_previous=None):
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
            if expected_previous is not None and (not old or retirement_snapshot(old) != expected_previous):
                raise ValueError("Indexed document changed since preview")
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
            if old:
                db.execute("PRAGMA secure_delete=ON")
                # Allocate new chunk ids while old ones still exist, so a
                # prior citation can't resolve to replacement text.
                previous_max = db.execute("SELECT max(id) FROM knowledge_chunks WHERE document=?", (ident,)).fetchone()[0]
                db.execute("""UPDATE knowledge_documents SET name=?,url=?,version=?,digest=?,share=?,updated=?
                    WHERE id=?""", (name, url, version, digest, int(share), stamp(), ident))
            else:
                db.execute("INSERT INTO knowledge_documents VALUES(?,?,?,?,?,?,?,?)",
                           (ident, name, source, url, version, digest, int(share), stamp()))
            db.executemany("""INSERT INTO knowledge_chunks(document,ordinal,heading,body,source_line_start,source_line_edges)
                           VALUES(?,?,?,?,?,?)""",
                           [(ident, i, heading, body, line, edges)
                            for i, (heading, body, line, edges) in enumerate(data, 1)])
            if old:
                db.execute("DELETE FROM knowledge_chunks WHERE document=? AND id<=?", (ident, previous_max))
                if old["retired_at"]:
                    db.execute("DELETE FROM knowledge_pack_retirements WHERE document=?", (ident,))
        return ident

    @staticmethod
    def _prepare(raw, extension):
        text = extract(raw, extension)
        if SECRET.search(text) or any(ord(c) < 32 and c not in "\t\n" for c in text):
            raise ValueError("Document or metadata may contain credentials or invalid controls")
        data = list(source_chunks(text) if extension in LINE_MAPPED_CODE
                    else ((heading, body, None, None) for heading, body in chunks(text)))
        if not data:
            raise ValueError("Document contains no indexable text")
        return data

    def bind_source(self, ident, binding, expected, *, approve=False):
        """Change only caller-selected identity; sharing is never modified."""
        if approve is not True or (expected is not None and
                (type(expected) is not str or not re.fullmatch(r"[0-9a-f-]{36}", expected))):
            raise ValueError("Source association requires explicit approval and a revision")
        with self.tx() as db:
            row = db.execute("""SELECT d.name,d.digest,b.revision FROM knowledge_documents d
                LEFT JOIN knowledge_source_bindings b ON b.document=d.id AND b.digest=d.digest
                WHERE d.id=? AND d.source GLOB 'upload:*'""",(ident,)).fetchone()
            if not row or row["revision"] != expected:
                raise ValueError("Missing document or changed source association")
            if binding is None:
                db.execute("DELETE FROM knowledge_source_bindings WHERE document=?", (ident,))
                return None
            suffix = Path(row["name"]).suffix.lower()
            project, edition, path = source_links.validate_binding(binding, suffix)
            if SECRET.search(project + "\n" + edition + "\n" + path):
                raise ValueError("Invalid source association")
            revision = str(uuid.uuid4())
            try:
                db.execute("""INSERT INTO knowledge_source_bindings VALUES(?,?,?,?,?,?)
                    ON CONFLICT(document) DO UPDATE SET digest=excluded.digest,project=excluded.project,
                    edition=excluded.edition,logical_path=excluded.logical_path,revision=excluded.revision""",
                    (ident, row["digest"], project, edition, path, revision))
            except sqlite3.IntegrityError:
                raise ValueError("Conflicting source identity") from None
            return {"project": project, "edition": edition, "path": path, "revision": revision}

    def list(self):
        with self.tx(False) as db:
            rows = [dict(row) for row in db.execute("""SELECT d.*, r.retired_at,
                b.project,b.edition,b.logical_path,b.revision AS binding_revision
                FROM knowledge_documents d LEFT JOIN knowledge_pack_retirements r ON r.document=d.id
                LEFT JOIN knowledge_source_bindings b ON b.document=d.id AND b.digest=d.digest
                ORDER BY d.name,d.id""")]
        for row in rows:
            binding = {key: row.pop(column) for key, column in (
                ("project", "project"), ("edition", "edition"), ("path", "logical_path"),
                ("revision", "binding_revision"))}
            if binding["revision"] is not None:
                row["source_binding"] = binding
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

    def search(self, query, limit=4, *, shared=False, document=None, bundled_only=False, _companion=False):
        if not 1 <= limit <= 20:
            raise ValueError("Limit must be between 1 and 20")
        terms = sorted(words(query) - QUERY_FILLER)[:16]
        groups = [{term, *ALIASES.get(term, ())} for term in terms]
        # Only reviewed references use inflection matching. Keep private files literal.
        pack_groups = []
        for term, group in zip(terms, groups):
            forms = set(group)
            if term.isascii() and term.isalpha() and len(term) >= 5 and term.endswith("s") and not term.endswith(("ss", "us", "is")):
                forms.add(term[:-1])
            pack_groups.append(forms)
        expanded = sorted(set().union(*pack_groups))
        if not terms:
            return []
        # Quote every term so document queries cannot introduce FTS operators.
        expression = " OR ".join(f'"{term}"' for term in expanded)
        projection = """SELECT d.source GLOB 'sora-pack:*' AS managed,d.id AS document,d.name,d.url,d.version,d.updated,c.id,c.ordinal,c.heading,c.body,
            c.source_line_start,c.source_line_edges,d.digest AS source_sha256"""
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
            matched = {}
            for row in lexical:
                body = row["body"]
                if row["managed"]:
                    body = body.partition("\n\nOriginal study note")[0]
                tokens = words(body + " " + (row["heading"] or ""))
                variants = pack_groups if row["managed"] else groups
                covered = {t for t, g in zip(terms, variants) if g & tokens}
                coverage = len(covered)
                if row["managed"]:
                    if len(groups) >= 3:
                        covered -= {"after", "before", "during", "between", "about"}
                        coverage = len(covered)
                    matched[row["id"]] = covered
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
        # When several eligible editions share a filename, prioritize the
        # requested numeric version within that group. Never promote a weak
        # match above unrelated documents or infer a "latest" version.
        editions = set(re.findall(r"(?<![\w.])(?:v|version\s+)(\d+(?:\.\d+)*)(?!\w|\.\d)", query, re.I))
        if len(editions) == 1:
            by_name = {}
            for i, row in enumerate(options):
                if not row["managed"] and row["version"]:
                    by_name.setdefault(row["name"], []).append(i)
            version = editions.pop()
            for indices in by_name.values():
                rows = [options[i] for i in indices]
                rows.sort(key=lambda row: row["version"].lower().removeprefix("v") != version)
                for i, row in zip(indices, rows):
                    options[i] = row
        # In a single-topic lookup a strong pack often attracts unrelated
        # two-word matches in examples. Keep ties, additional heading concepts,
        # explicit comparisons, semantic hits and all owner documents.
        compare = bool(re.search(r"\b(?:and|or|versus|vs|compare|both)\b|[&+]", query, re.I))
        versions = {}
        for row in options:
            if not row["managed"] and row["version"]:
                versions.setdefault(row["name"], set()).add(row["version"])
        output, seen, included = [], set(), []
        for row in options:
            covered = matched.get(row["id"])
            if covered and included and row["id"] not in scores:
                # Preserve the existing suppression of strict two-term subsets.
                if len(covered) == 2 and any(covered < previous for previous in included):
                    continue
                strongest = max(included, key=len)
                if not compare and len(strongest) >= 3 and len(covered) < len(strongest):
                    extra = covered - strongest - {"should"}
                    heading = words(row["heading"] or "")
                    if not extra or (len(covered) == 2 and len(extra) == 1 and not heading & extra):
                        continue
            # Case and indentation can change program behavior. Section headings
            # also disambiguate identical prose about different versions.
            version_key = ((row["name"], row["version"]) if not row["managed"] and row["version"]
                           and len(versions[row["name"]]) > 1 else None)
            body = (row["heading"], row["body"], version_key)
            if body in seen:
                continue
            seen.add(body)
            if covered:
                included.append(covered)
            output.append(search_result(row, ranked, scores))
            if len(output) == limit:
                break
        if (_companion and shared and not bundled_only and output and len(output) < limit
                and (pair := SYMBOL_PAIR.fullmatch(query.strip()))):
            found = named_companion(set(pair.groups()), output[0], lexical, ranks, output)
            if found:
                row, name = found
                output.append(search_result(row, {row["id"]}, {}) | {"_companion_name": name})
        return output

    def guide(self, name):
        """Only current approved packs can support a guided check, never lookalike uploads."""
        indexed = {r["source"]: r["id"] for r in self.list() if r.get("lifecycle") == "current"}
        sections, evidence = [], []
        for key, topic, check in GUIDES[name]:
            document = indexed.get(PACK_SOURCE + key)
            rows = self.search(topic, 1, document=document, bundled_only=True) if document else []
            if rows:
                citation = f"K{len(evidence)+1}"
                evidence.append(dict(rows[0], citation=citation))
                sections.append({"topic": topic, "citations": [citation], "check": check})
            else:
                sections.append({"topic": topic, "citations": [], "missing": key})
        return {"sections": sections, "evidence": evidence}

    def brief(self, topics):
        """Local only. Preserve empty sections and cite each distinct chunk once."""
        sections, evidence = [], {}
        for topic in topics:
            citations = []
            rows = distinct_statements(self.search(topic, limit=8))
            # Prefer a different document over another chunk of the first
            # document only when it covers the same literal terms or more.
            if len(rows) > 2 and rows[0]["document"] == rows[1]["document"]:
                terms = words(topic) - QUERY_FILLER

                def coverage(row):
                    return terms & words(row["body"] + " " + (row["heading"] or ""))

                required = coverage(rows[1])
                for other in rows[2:]:
                    if (other["document"] != rows[0]["document"] and required
                            and required <= coverage(other) and other["match"] == rows[1]["match"]):
                        rows[1] = other
                        break
            for row in rows[:2]:
                key = (row["document"], row["chunk_id"], row["version"], row["body"])
                if key not in evidence:
                    evidence[key] = dict(row, citation=f"K{len(evidence)+1}")
                citations.append(evidence[key]["citation"])
            sections.append({"topic": topic, "citations": citations})
        return {"sections": sections, "evidence": list(evidence.values())}

    def context(self, query, limit=4, budget=3200, *, compact=False, bundled_only=False):
        started = time.monotonic()
        terms = words(query) - QUERY_FILLER
        candidates, qualified = [], set()
        filters = {"bundled_only": True} if bundled_only else {}
        companion = None
        if compact and not bundled_only:
            filters["_companion"] = True
        for row in self.search(query, limit, shared=True, **filters):
            name = row.pop("_companion_name", None)
            if name is not None:
                companion = (row, name)
                continue
            if compact and applicability_spans(row["body"]):
                qualified.add(row["chunk_id"])
                row = compact_evidence(row, terms)
            body, start, end = evidence_window(row, terms, 720)
            if row["chunk_id"] in qualified and not preserves_applicability(row["body"], start, end):
                return "[]"
            if not body:
                continue
            if body != row["body"]:
                row = slice_evidence(row, start, end)
            candidates.append(row)
        data = pack_evidence(candidates, limit, budget, terms=terms, preserve_applicability=compact)
        if compact:
            if qualified - {row["chunk_id"] for row in data}:
                return "[]"
            data = [compact_evidence(row, terms) for row in data]
        if companion and data and data[0]["chunk_id"] == candidates[0]["chunk_id"] and len(data) < limit:
            row, name = companion
            body, start, end = evidence_window(row, {name.casefold()}, 720)
            if body and preserves_applicability(row["body"], start, end):
                if body != row["body"]:
                    row = slice_evidence(row, start, end)
                suffix = "." + row["format"]
                if name in declared_names(row["body"], suffix, row.get("source_line_edges")):
                    extra = row | {"citation": f"K{len(data)+1}",
                                   "relation": "Explicit name match; linkage not verified"}
                    if json_bytes([*data, extra]) <= budget:
                        data.append(extra)
        if (compact and not bundled_only and len(data) == 1 and re.fullmatch(IDENTIFIER, query.strip())
                and "." + data[0]["format"] in DECLARATION and "source_line_start" in data[0]):
            anchor = data[0]
            with self.tx(False) as db:
                match = source_links.resolve(db, anchor, query.strip())
            status = source_links.UNRESOLVED
            if match and match["chunk_id"] == anchor["chunk_id"]:
                if match["body"] == anchor["body"]:
                    status = match["relation"]
            elif match and len(data) < limit:
                extra = match | {"citation": "K2"}
                if json_bytes([anchor, extra]) <= budget:
                    data.append(extra)
            if len(data) == 1 and json_bytes([anchor | {"relation": status}]) <= budget:
                anchor["relation"] = status
        payload = json.dumps(data, ensure_ascii=False)
        logging.getLogger(__name__).info("Knowledge lookup chunks=%d bytes=%d elapsed_ms=%.3f",
                                        len(data), len(payload.encode("utf-8")),
                                        (time.monotonic()-started)*1000)
        return payload
