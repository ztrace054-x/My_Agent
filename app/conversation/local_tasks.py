"""Private, sequential task runner for trusted local application callers.

Only immutable inputs, fixed readers and in-memory reports. Neither a model
nor a stored receipt can create a grant. No general callback for execution.
"""
from base64 import b64decode
from secrets import token_urlsafe
from threading import Lock
from dataclasses import dataclass, field
from hashlib import sha256
import json
import re
import sqlite3
from time import time
from types import MappingProxyType
from typing import Callable

from . import calculator, documents, public_intelligence as public, skill_execution, vulnerability_records
from .artifact_adapters import json_document, parse_artifact, MAX_ARTIFACT_BYTES
from .nexus_tools import calculator_scope, csv_scope, ToolRun, ToolRejected
from .operations import event
from .store import Problem
from .workspace_tools import file_sha256, valid_path


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def digest(raw):
    return sha256(raw).hexdigest()


@dataclass(frozen=True)
class Step:
    key: str
    tool: str
    resource: str
    parameter: str = field(default="", repr=False)
    raw: bytes = field(default=b"", repr=False)
    needs: tuple[str, ...] = ()

    def identity(self):
        return (self.key, self.tool, 1, self.resource, self.parameter, digest(self.raw), self.needs)


@dataclass(frozen=True)
class Plan:
    owner: str
    project: str
    task: str
    steps: tuple[Step, ...]
    destination: str = "local"
    provider: str = "none"
    model: str = "none"
    disclosure: str = "none"
    cost: int = 0
    effect: str = "read"

    def terminals(self):
        return {s.key for s in self.steps} - {key for s in self.steps for key in s.needs}

    def fingerprint(self):
        return digest(encode([self.owner, self.project, self.task, self.destination, self.provider,
                              self.model, self.disclosure, self.cost, self.effect,
                              [step.identity() for step in self.steps]]))


@dataclass(frozen=True)
class Grant:
    fingerprint: str
    session: str = field(repr=False)
    expires: int
    current: Callable[[str, str], bool] = field(repr=False)

    def check(self, fingerprint, session):
        if (self.fingerprint != fingerprint or self.session != session or not session
                or type(self.expires) is not int or time() >= self.expires
                or self.current(session, fingerprint) is not True or time() >= self.expires):
            raise PermissionError("task_denied")


# Input kinds are intentionally disjoint. All implementations are local.
INPUTS = MappingProxyType({
    "calculate": "expression", "csv_statistics": "column", "json": "field",
    "sha256": "snapshot", "markdown": "snapshot", "pdf": "snapshot",
    "inspect-source": "workspace", "file-sha256": "workspace",
    "github-repo": "repository", "github-source": "commit",
    "assessment": "snapshot", "kev": "snapshot", "documentation": "official",
    "knowledge": "document", "memory": "project", "report": "dependencies",
})
OFFICIAL = frozenset({"https://developers.openai.com/api/docs/" + path for path in (
    "models/gpt-6-luna", "models/gpt-6.1-terra", "guides/function-calling", "pricing")})
NAME = re.compile(r"[a-zA-Z0-9_-]{1,128}")


def validate(plan):
    if (type(plan.steps) is not tuple or not 1 <= len(plan.steps) <= 8
            or any(type(x) is not str or not NAME.fullmatch(x) for x in (plan.owner, plan.project, plan.task))
            or type(plan.cost) is not int or (plan.destination, plan.provider, plan.model, plan.disclosure,
               plan.cost, plan.effect) != ("local", "none", "none", "none", 0, "read")):
        raise ValueError("invalid_plan")
    seen = set()
    size = 0
    for step in plan.steps:
        if (type(step) is not Step or type(step.key) is not str or not NAME.fullmatch(step.key)
                or step.key in seen or type(step.tool) is not str or step.tool not in INPUTS
                or type(step.needs) is not tuple or len(step.needs) > 8
                or not all(type(key) is str and key in seen for key in step.needs)
                or len(set(step.needs)) != len(step.needs)
                or type(step.resource) is not str or not 1 <= len(step.resource.encode()) <= 320
                or type(step.parameter) is not str or len(step.parameter.encode()) > 512
                or type(step.raw) is not bytes or len(step.raw) > MAX_ARTIFACT_BYTES):
            raise ValueError("invalid_step")
        seen.add(step.key)
        size += len(step.raw)
        kind = INPUTS[step.tool]
        snapshot = kind in {"snapshot", "field", "column", "official", "repository", "commit"}
        if (size > 1_048_576 or snapshot != bool(step.raw)
                or bool(step.parameter) != (kind not in {"snapshot", "official", "repository"})):
            raise ValueError("invalid_input")
        if kind == "workspace" and (not valid_path(step.resource, step.tool)
                                     or not re.fullmatch("[0-9a-f]{64}", step.parameter)):
            raise ValueError("invalid_workspace")
        if kind == "official" and step.resource not in OFFICIAL:
            raise ValueError("unknown_source")
        if kind == "dependencies" and (not step.needs or step.parameter not in {"markdown", "json"}):
            raise ValueError("invalid_report")
        if kind == "project" and step.resource != plan.project:
            raise PermissionError("project_mismatch")
        if kind == "column":
            csv_scope(step.key, step.parameter, step.raw)
        if kind == "expression":
            calculator_scope(step.parameter)
        if kind == "repository":
            public.github_repo_target({"repository": step.resource})
        if kind == "commit":
            github_input(step)


def github_input(step):
    commit, path = step.parameter.split(":", 1)
    return public.github_target({"repository": step.resource, "commit": commit, "path": path})


# A private caller supplies snapshots or exact document IDs. Only the request
# selects operations. Neither an attachment nor a retrieved row is parsed as a plan.
_SOURCE = re.compile(r"[\w\u0980-\u09ff-]{1,96}\.(?:md|txt|csv|json|pdf)")
_FIELD = r"([\w\u0980-\u09ff-]{1,120})"
_READS = (
    (r"(?:summarize csv(?: column)?|সিএসভি সারাংশ|গড় বের করো|average (?:the )?csv column) " + _FIELD,
     "csv_statistics", ".csv"),
    (r"(?:find |calculate )?(?:the )?(?:mean|average) of (?:column )?" + _FIELD + r" in (?:the )?csv",
     "csv_statistics", ".csv"),
    (r"(?:extract json|জেসন থেকে) " + _FIELD, "json", ".json"),
    (r"(?:extract|get) (?:the )?(?:field )?" + _FIELD + r" from (?:the )?json", "json", ".json"),
    (r"compare (?:the )?(?:two )?documents|নথি তুলনা(?: করো)?", "compare", (".md", ".txt", ".pdf")),
    (r"(?:read|extract text from) (?:the )?documents?|নথি পড়ো", "text", (".md", ".txt", ".pdf")),
    (r"(?:read|extract text from) (?:the )?pdf", "pdf", ".pdf"),
    (r"review (?:assessments|(?:the )?security reports?)|প্রতিবেদন পর্যালোচনা", "assessment", ".csv"),
    (r"review (?:the )?(?:kev )?advisory|পরামর্শ পর্যালোচনা", "kev", ".json"),
    (r"hash (?:the )?files?|calculate sha256", "sha256", (".md", ".txt", ".json", ".csv", ".pdf")),
)
_FORMAT = re.compile(r"(?:please |can you |could you )?(.+?)"
                     r"(?: (?:as|in|and return|and save as) (?:a )?(json|markdown)(?: report)?"
                     r"| (জেসন|মার্কডাউন) হিসেবে)[.।?]?", re.I)


def _style(match):
    return match[2].lower() if match[2] else {"জেসন": "json", "মার্কডাউন": "markdown"}[match[3]]


def _snapshot_steps(goal, sources):
    # Public data is supplied as bytes. Repository identity comes from the
    # owner request, never from the supplied metadata or embedded links.
    github = re.fullmatch(r"review github (\S+)(?: at ([a-f0-9]{40}) file (\S+))?", goal, re.I)
    docs = re.fullmatch(r"compare (?:the )?(?:official )?documentation", goal, re.I)
    remediation = re.fullmatch(r"(?:prepare |create )?(?:a )?remediation report", goal, re.I)
    parameter = ""
    minimum, maximum = 1, 7
    if github:
        minimum = maximum = 2 if github[2] else 1
        tool, suffix = "github-repo", ".json"
    elif docs:
        minimum = 2
        tool, suffix = "documentation", ""
    elif remediation:
        minimum = maximum = 2
        tool, suffix = "assessment", (".csv", ".json")
    else:
        for pattern, tool, suffix in _READS:
            if match := re.fullmatch(pattern, goal, re.I):
                parameter = match[1] if match.groups() else ""
                break
        else:
            if re.fullmatch(r"summarize csv(?: column)?|average (?:the )?csv column", goal, re.I):
                raise ValueError("missing_column")
            if re.fullmatch(r"extract json|extract (?:the )?field from json", goal, re.I):
                raise ValueError("missing_field")
            raise ValueError("unsupported_deliverable")
        if tool == "compare":
            minimum = 2
            # An explicit cardinality is part of the requested source scope.
            if re.fullmatch(r"compare (?:the )?two documents", goal, re.I):
                maximum = 2
    if len(sources) < minimum:
        raise ValueError("missing_sources")
    if len(sources) > maximum:
        raise ValueError("unexpected_sources")
    names, steps = set(), []
    for i, source in enumerate(sources):
        if type(source) is not tuple or len(source) != 2:
            raise ValueError("invalid_source")
        name, raw = source
        if type(name) is not str or name.casefold() in names:
            raise ValueError("invalid_source")
        if docs:
            if name not in OFFICIAL:
                raise ValueError("invalid_source")
        elif not _SOURCE.fullmatch(name) or not name.endswith(suffix):
            raise ValueError("invalid_source")
        names.add(name.casefold())
        reader, resource, arg, needs = tool, name, parameter, ()
        if github:
            resource = github[1]
            if i:
                reader, arg, needs = "github-source", github[2] + ":" + github[3], ("read0",)
        elif remediation:
            reader = "kev" if name.endswith(".json") else "assessment"
        elif tool in {"compare", "text"}:
            reader = "pdf" if name.endswith(".pdf") else "markdown"
        steps.append(Step(f"read{i}", reader, resource, arg, raw, needs))
    if remediation and {s.tool for s in steps} != {"kev", "assessment"}:
        raise ValueError("invalid_source")
    return steps


def _plan_steps(request, sources, project, documents):
    if (type(request) is not str or len(request) > 512 or not request.isprintable()
            or type(sources) is not tuple or len(sources) > 7
            or type(documents) is not tuple or len(documents) > 6):
        raise ValueError("invalid_arguments")
    match = _FORMAT.fullmatch(" ".join(request.split()))
    if not match:
        raise ValueError("unsupported_deliverable")
    goal = match[1]
    style = _style(match)
    brief = re.fullmatch(r"(?:compare (?:project )?memory and knowledge(?: for)?|স্মৃতি ও নথি তুলনা) (.{1,120})",
                         goal, re.I)
    if brief:
        if (sources or not documents or any(type(d) is not str or not NAME.fullmatch(d)
                                            for d in documents) or len(set(documents)) != len(documents)):
            raise ValueError("invalid_documents")
        query = brief[1].strip()
        steps = [Step("owner", "memory", project, query)]
        steps.extend(Step(f"doc{i}", "knowledge", doc, query) for i, doc in enumerate(documents))
    elif documents:
        raise ValueError("unexpected_documents")
    elif (expression := calculator.expression(goal)) and calculator.SCALAR.fullmatch(expression):
        if sources:
            raise ValueError("unexpected_sources")
        steps = [Step("answer", "calculate", "input", expression)]
    else:
        steps = _snapshot_steps(goal, sources)
    steps.append(Step("summary", "report", "local", style, needs=tuple(s.key for s in steps)))
    return tuple(steps)


# Compare only explicit, single-line scalar assignments. Keep the original
# spellings in sources. Never infer equivalence of units or unrelated fields.
_FACT = re.compile(r"(?:(correction|সংশোধন)[: ]+)?([\w\u0980-\u09ff-]{1,64})"
                   r"\s*[:=]\s*([-+]?[0-9০-৯]{1,32}(?:\.[0-9০-৯]{1,18})?)", re.I)


def _compare(sources):
    facts = {}
    evidence = set()
    corrections = {}
    for key, source in sources.items():
        result, tool = source["result"], source["tool"]
        if tool == "memory":
            rows = ((r["content"], r["id"], r["updated"]) for r in result["records"])
        elif tool == "knowledge":
            rows = ((r["body"], r["chunk_id"], None) for r in result["chunks"])
        elif tool in {"documentation", "markdown", "pdf"}:
            rows = [(result["text"], source["source"], None)]
        else:
            continue
        evidence.add(key)
        for text, ref, updated in rows:
            for line in text.splitlines():
                match = _FACT.fullmatch(line.strip())
                if not match:
                    continue
                marker, field, number = match.groups()
                number = number.translate(calculator.TRANSLATE)
                integer, _, fraction = number.partition(".")
                normalized = str(abs(int(integer))) + ("." + fraction.rstrip("0")).rstrip(".")
                number = ("-" if integer.startswith("-") and normalized != "0" else "") + normalized
                values = facts.setdefault(field, {})
                values.setdefault(number, set()).add((key, ref))
                if updated and marker:
                    corrections.setdefault(field, {}).setdefault(updated, set()).add(number)
    if len(evidence) < 2:
        return {}
    comparison = {}
    for field, values in facts.items():
        missing = evidence - {k for refs in values.values() for k, _ in refs}
        item = {"status": "conflict" if len(values) > 1 else "incomplete" if missing else "agreement",
                "values": {v: [list(ref) for ref in sorted(refs)] for v, refs in values.items()}, "missing": sorted(missing)}
        if field in corrections:
            by_date = corrections[field]
            latest = by_date[max(by_date)]
            if len(latest) == 1:
                item["owner_correction"] = next(iter(latest))
        comparison[field] = item
    return comparison


def report(inputs, style):
    observations = {}
    sources = {}
    for key, value in inputs.items():
        if value["tool"] == "assessment":
            for row in value["result"]["observations"]:
                refs = observations.setdefault(encode(row), [])
                if value["source"] not in refs:
                    refs.append(value["source"])
        else:
            sources[key] = value
    findings = [{"reported": json.loads(row), "sources": refs, "verification": "unverified",
                 "remediation": "Owner review required. Confirm applicability and record remediation evidence."}
                for row, refs in observations.items()]
    # Correlate by an explicit identifier only. An advisory is evidence of
    # published guidance, never proof that a reported condition applies.
    advisories = [v for v in sources.values() if v["tool"] == "kev"]
    if advisories and observations:
        if any(not item["result"]["actions"] for item in advisories):
            raise ToolRejected("missing_evidence")
        for finding in findings:
            ids = {m[0].upper() for m in vulnerability_records.IDENTIFIERS["CVE"].finditer(
                " ".join(finding["reported"].values()))}
            finding["guidance"] = [{"source": item["source"], **item["result"]}
                                   for item in advisories if item["result"]["reported"] in ids]
    result = {"sources": sources, "findings": findings}
    if scalars := _compare(sources):
        result["facts"] = scalars
    if {"memory", "knowledge"} <= {v["tool"] for v in sources.values()}:
        result["review"] = ("Review possible conflicts. Apply current owner corrections first. "
                            "Document excerpts remain evidence of their cited revision.")
    documents_by_url = {v["resource"]: v["result"]["text"] for v in sources.values()
                        if v["tool"] == "documentation"}
    if len(documents_by_url) >= 2:
        lines = [set(text.splitlines()) for text in documents_by_url.values()]
        shared = set.intersection(*lines)
        result["comparison"] = {url: sorted(set(text.splitlines()) - shared)
                                for url, text in documents_by_url.items()}
    markdown = {key: set(v["result"]["text"].splitlines()) for key, v in sources.items()
                if v["tool"] in {"markdown", "pdf"}}
    if len(markdown) >= 2:
        common = set.intersection(*markdown.values())
        result["differences"] = {key: sorted(lines - common) for key, lines in markdown.items()}
    if style == "json":
        return result
    # Treat supplied text as inert data even if it includes Markdown fences.
    return {"markdown": "# Local evidence\n\n" + "\n".join(
        "    " + line for line in json.dumps(result, indent=2, ensure_ascii=False).splitlines())}


# Explicit allowlist for one reconstruction per read on authorized resume.
# Future tools, dynamic reads and side effects must never inherit this policy.
_REBUILD = frozenset({"calculate", "csv_statistics", "json", "sha256", "markdown",
                      "assessment", "kev", "documentation", "github-repo", "github-source", "report"})


def _contention(exc):
    return (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _receipts(row, plan, fingerprint):
    """A committed prefix is required even for a digest-only replay."""
    try:
        records = json.loads(row["receipts"])
    except (ValueError, RecursionError):
        raise ToolRejected("invalid_receipts") from None
    if (type(records) is not dict or len(records) > len(plan.steps)
            or (row["state"] == "completed" and len(records) != len(plan.steps))):
        raise ToolRejected("invalid_receipts")
    for step in plan.steps[:len(records)]:
        entry = records.get(step.key)
        if (type(entry) is not dict or set(entry) != {"tool", "operation", "digest"}
                or entry["tool"] != step.tool or type(entry["digest"]) is not str
                or not re.fullmatch("[a-f0-9]{64}", entry["digest"])
                or entry["operation"] != digest(encode([fingerprint, step.key]))):
            raise ToolRejected("invalid_receipts")
    return records


class LocalTasks:
    def __init__(self, store, memory, knowledge, *, workspace=None):
        self.store, self.memory, self.knowledge = store, memory, knowledge
        self.workspace = workspace

    def plan_request(self, project, task, request, *, sources=(), documents=()):
        """Compile a local deliverable without I/O, approval or provider fallback."""
        plan = Plan(self.memory.owner, project, task, _plan_steps(request, sources, project, documents))
        validate(plan)
        return plan

    def plan_source(self, project, task, request, *, path, sha256):
        """Trusted workspace callers must supply both the path and expected digest."""
        if type(request) is not str or not request.isprintable() or len(request) > 512:
            raise ValueError("invalid_arguments")
        match = _FORMAT.fullmatch(request.strip())
        if not match or not re.fullmatch(r"inspect (?:the )?(?:python )?source|কোড পরীক্ষা করো", match[1], re.I):
            raise ValueError("unsupported_deliverable")
        style = _style(match)
        plan = Plan(self.memory.owner, project, task, (
            Step("source", "inspect-source", path, sha256),
            Step("summary", "report", "local", style, needs=("source",))))
        validate(plan)
        return plan

    def _execute(self, plan, step, inputs, check):
        name, raw, arg, resource = step.tool, step.raw, step.parameter, step.resource
        if name in {"calculate", "csv_statistics"}:
            scope = calculator_scope(arg) if name == "calculate" else csv_scope(step.key, arg, raw)
            run = ToolRun(scope, authorized=check, cancelled=lambda: False)
            return run.execute(name, step.key, encode(dict(scope._arguments)).decode(), terminal=True).result()
        if name == "sha256":
            return file_sha256(raw, resource)
        if name == "json":
            obj = json_document(raw.decode())
            if type(obj) is not dict or arg not in obj:
                raise ToolRejected("missing_field")
            return {"field": arg, "value": obj[arg]}
        if name in {"markdown", "documentation", "pdf"}:
            text = documents.extract(raw, ".pdf" if name == "pdf" else ".md")
            if not text.strip():
                raise ToolRejected("missing_evidence")
            return {"text": text}
        if name in {"inspect-source", "file-sha256"}:
            if not self.workspace:
                raise PermissionError("workspace_unavailable")
            with skill_execution.workspace_fd(self.workspace) as fd:
                result = skill_execution.invoke(name, fd, resource, lambda: not check(), expected_sha256=arg if name == "inspect-source" else None)
            if result["sha256"] != arg:
                raise PermissionError("source_changed")
            if name == "inspect-source":
                result["summary"] = (f"Python source has {result['lines']} lines and {result['imports']} "
                                     f"import statements. Bare exception handlers: {result['bare_exception_handlers']}.")
            return result
        if name in {"github-repo", "github-source"}:
            payload = json_document(raw.decode())
            if name == "github-repo":
                value, url = public.github_repo_record(payload, resource)
            else:
                value, url = public.github_record(payload, github_input(step)[1])
            return {"citation": url, "record": value}
        if name == "assessment":
            return {"observations": [{"title": row.title, "description": row.description, "evidence": row.evidence}
                                     for row in parse_artifact("evidence-csv", raw)]}
        if name == "kev":
            record = vulnerability_records.kev(json_document(raw.decode()))
            if not record:
                raise ValueError("invalid_advisory")
            return {"reported": record.id, "actions": list(record.fixes), "applicability": "unknown"}
        if name == "memory":
            if self.memory.owner != plan.owner:
                raise PermissionError("owner_mismatch")
            rows = self.memory.search(arg, plan.project, limit=20, exclude_planning=True)
            if not rows:
                raise ToolRejected("missing_evidence")
            corrections = [r for r in rows if re.match(
                r"^(?:correction|সংশোধন)[: ]", r["content"].strip(), re.I)]
            if corrections:
                latest = max(corrections, key=lambda row: row["updated"])
                rows = [latest] + [row for row in rows if row is not latest]
            rows = rows[:5]
            return {"records": [{k: row[k] for k in ("id", "content", "updated", "version")}
                                for row in sorted(rows, key=lambda r: r["updated"], reverse=True)]}
        if name == "knowledge":
            with self.store.tx(False) as db:
                binding = db.execute("""SELECT b.revision,d.digest FROM knowledge_source_bindings b
                    JOIN knowledge_documents d ON b.document=d.id AND b.digest=d.digest
                    WHERE b.document=? AND b.project=?""", (resource, plan.project)).fetchone()
            if not binding:
                raise PermissionError("project_mismatch")
            rows = self.knowledge.search(arg, document=resource)
            with self.store.tx(False) as db:
                current = db.execute("""SELECT revision,digest FROM knowledge_source_bindings
                    WHERE document=? AND project=?""", (resource, plan.project)).fetchone()
            if current != binding or any(row["document"] != resource for row in rows):
                raise PermissionError("document_mismatch")
            if not rows:
                raise ToolRejected("missing_evidence")
            return {"revision": binding[0], "digest": binding[1], "chunks": [
                {k: row[k] for k in ("chunk_id", "heading", "body")} for row in rows]}
        if name == "report":
            return report(inputs, arg)
        raise ValueError("unsupported_operation")

    def run(self, plan, grant, session, *, cancelled, previous=None):
        """Never retry a claim or a failed commit. Recovery needs a live grant."""
        try:
            return self._run(plan, grant, session, cancelled, previous)
        except sqlite3.OperationalError as exc:
            if not _contention(exc):
                raise
            raise Problem(503, "database_contention") from exc

    def _run(self, plan, grant, session, cancelled, previous):
        if previous is not None and type(previous) is not dict:
            raise ValueError("invalid_previous")
        validate(plan)
        fingerprint = plan.fingerprint()
        task = digest(encode([plan.owner, plan.task]))
        if self.memory.owner != plan.owner:
            raise PermissionError("owner_mismatch")

        def check():
            if cancelled():
                raise ToolRejected("tool_cancelled")
            grant.check(fingerprint, session)
            return True

        # Denied callers cannot create tasks or claim another runner's work.
        grant.check(fingerprint, session)
        if cancelled():
            return {"task": task, "state": "cancelled", "error": "tool_cancelled",
                    "receipts": {}, "reused": [], "outputs": {}, "result_available": False}
        with self.store.tx(False) as db:
            saved = db.execute("SELECT * FROM local_tasks WHERE id=?", (task,)).fetchone()
        if saved and saved["state"] == "completed":
            if saved["plan"] != fingerprint:
                raise ToolRejected("task_conflict")
            receipts = _receipts(saved, plan, fingerprint)
            check()
            return self._replay(plan, task, previous, receipts, check)
        with self.store.tx() as db:
            row = db.execute("SELECT * FROM local_tasks WHERE id=?", (task,)).fetchone()
            if row and (row["plan"] != fingerprint or row["state"] in {"ready", "executing", "verifying", "completed"}):
                raise ToolRejected("task_conflict")
            receipts = _receipts(row, plan, fingerprint) if row else {}
            if not row:
                db.execute("INSERT INTO local_tasks VALUES(?,?,?,?)", (task, fingerprint, "planning", "{}"))
            db.execute("UPDATE local_tasks SET state='awaiting_authorization' WHERE id=?", (task,))
            db.execute("UPDATE local_tasks SET state='ready' WHERE id=?", (task,))
        state = "ready"
        outputs = {}
        reused = []
        rebuilt = []
        terminals = plan.terminals()
        needed = terminals | {key for step in plan.steps if step.tool == "report" for key in step.needs}

        def transition(target, pending=None):
            nonlocal state, receipts
            updated = receipts if pending is None else pending
            # On contention only attempt an immediate state cleanup. A persistent
            # lock leaves the claim to the normal cold-start interruption sweep.
            with self.store.tx(**({"timeout": 0} if target == "interrupted" else {})) as db:
                if not db.execute("""UPDATE local_tasks SET state=?, receipts=?
                        WHERE id=? AND plan=? AND state=?""",
                        (target, encode(updated).decode(), task, fingerprint, state)).rowcount:
                    raise ToolRejected("lost_task_claim")
            state, receipts = target, updated

        error = None
        try:
            for step in plan.steps:
                op = digest(encode([fingerprint, step.key]))
                if step.tool == "report" and any(key not in outputs for key in step.needs):
                    raise ToolRejected("verified_result_required")
                inputs = {key: outputs[key] for key in step.needs if key in outputs}
                transition("executing")
                check()
                prior = receipts.get(step.key)
                value = None
                if prior is not None:
                    if step.tool not in _REBUILD:
                        raise ToolRejected("fresh_task_required")
                    value = (previous or {}).get(step.key)
                    if value is None and step.key not in needed and step.tool != "report":
                        transition("ready")
                        reused.append(step.key)
                        continue
                    if value is not None:
                        value = json.loads(encode(value))
                reconstructed = prior is not None and value is None
                if value is None:
                    result = self._execute(plan, step, inputs, check)
                    if type(result) is not dict or not result:
                        raise ToolRejected("verified_result_required")
                    value = {"tool": step.tool, "resource": step.resource, "result": result,
                             "source": digest(step.raw) if step.raw else op}
                transition("verifying")
                raw = encode(value)
                if len(raw) > 65536:
                    raise ToolRejected("result_limit")
                check()
                receipt = {"operation": op, "digest": digest(raw), "tool": step.tool}
                if prior is not None and prior != receipt:
                    raise ToolRejected("verified_result_required")
                transition("ready", receipts | {step.key: receipt})
                outputs[step.key] = value
                if prior is not None:
                    (rebuilt if reconstructed else reused).append(step.key)
            check()
            transition("completed")
        except sqlite3.OperationalError as exc:
            if not _contention(exc):
                raise
            error = "database_contention"
            transition("interrupted")
            outputs = {}
        except (PermissionError, ValueError, KeyError, RecursionError, OSError,
                Problem, skill_execution.ExecutionError) as exc:
            error = ("denied" if isinstance(exc, PermissionError) else
                     exc.code if isinstance(exc, ToolRejected) else
                     "tool_failure" if isinstance(exc, (OSError, skill_execution.ExecutionError)) else
                     "invalid_result")
            transition("cancelled" if error == "tool_cancelled" else "partial" if receipts else "failed")
            outputs = {}
        except Exception:
            # A programming error must stay visible without logging private data
            # or leaving a ready/executing claim behind on a healthy database.
            event("local_task_failed", "engine", reason="application_error", stage=state)
            transition("partial" if receipts else "failed")
            raise
        return {"task": task, "state": state, "error": error, "receipts": receipts,
                "reused": reused, "outputs": outputs,
                "result_available": state == "completed" and terminals <= outputs.keys(),
                **({"rebuilt": rebuilt} if rebuilt else {})}

    @staticmethod
    def _replay(plan, task, previous, receipts, check):
        # A rejected replay must never downgrade a completed task.
        for step in plan.steps:
            if step.tool in {"memory", "knowledge", "inspect-source", "file-sha256"}:
                raise ToolRejected("fresh_task_required")
        replay = json.loads(encode(previous or {}))
        valid = (type(replay) is dict and all(
            key in receipts and digest(encode(value)) == receipts[key]["digest"]
            for key, value in replay.items()))
        if not valid:
            return {"task": task, "state": "failed", "error": "verified_result_required",
                    "receipts": {}, "reused": [], "outputs": {}, "result_available": False}
        check()
        # A completed receipt proves execution, not delivery of the result.
        # Intermediate outputs alone cannot satisfy the original deliverable.
        deliverables = plan.terminals()
        return {"task": task, "state": "completed", "error": None, "receipts": receipts,
                "reused": list(receipts), "outputs": replay,
                "result_available": deliverables <= replay.keys()}


class LocalApprovals:
    """Short-lived per-session previews. Never retain inputs or session tokens."""

    allowed = frozenset({"calculate", "csv_statistics", "json", "sha256", "markdown",
                         "assessment", "kev", "report"})

    def __init__(self):
        self.pending = {}
        self.lock = Lock()

    @classmethod
    def parse(cls, owner, body):
        if (type(body) is not dict or set(body) != {"project", "task", "steps"}
                or type(body["steps"]) is not list or not 1 <= len(body["steps"]) <= 8):
            raise ValueError
        steps = []
        for row in body["steps"]:
            if (type(row) is not dict or set(row) != {"key", "tool", "resource", "parameter", "content", "needs"}
                    or type(row["tool"]) is not str or row["tool"] not in cls.allowed
                    or type(row["content"]) is not str or type(row["needs"]) is not list
                    or type(row["resource"]) is not str or not row["resource"].isprintable()):
                raise ValueError
            raw = b64decode(row["content"], validate=True)
            steps.append(Step(row["key"], row["tool"], row["resource"], row["parameter"], raw, tuple(row["needs"])))
        value = Plan(owner, body["project"], body["task"], tuple(steps))
        validate(value)
        return value

    @staticmethod
    def compile_request(engine, body):
        if (set(body) != {"project", "task", "request", "sources"}
                or type(body["sources"]) is not list or len(body["sources"]) > 7):
            raise ValueError("invalid_arguments")
        sources = []
        for item in body["sources"]:
            if (type(item) is not dict or set(item) != {"name", "content"}
                    or type(item["content"]) is not str):
                raise ValueError("invalid_source")
            sources.append((item["name"], b64decode(item["content"], validate=True)))
        plan = engine.local_tasks.plan_request(body["project"], body["task"], body["request"],
                                               sources=tuple(sources))
        # Never expose trusted workspace, Memory or KB readers on this route.
        snapshots = LocalApprovals.allowed | {"pdf", "documentation", "github-repo", "github-source"}
        if any(s.tool not in snapshots for s in plan.steps):
            raise ValueError("unsupported_deliverable")
        return plan

    def handle(self, engine, action, body, session, authorized):
        session_id = digest(session.encode())
        if action == "revoke":
            key = body.get("approval_id")
            if set(body) != {"approval_id"} or type(key) is not str:
                raise Problem(400, "invalid_approval")
            with self.lock:
                if key not in self.pending or self.pending[key][0] != session_id:
                    raise Problem(403, "task_denied")
                del self.pending[key]
            return {"revoked": True}
        raw = body.get("plan")
        natural = type(raw) is dict and "request" in raw
        try:
            plan = self.compile_request(engine, raw) if natural else self.parse(engine.memory.owner, raw)
            fingerprint = plan.fingerprint()
        except (ValueError, TypeError, RecursionError) as exc:
            reasons = {"missing_column", "missing_field", "missing_sources", "unexpected_sources",
                       "unsupported_deliverable", "invalid_source", "invalid_arguments"}
            raise Problem(400, str(exc) if natural and str(exc) in reasons else "invalid_plan") from None
        if action == "preview" and set(body) == {"plan"}:
            with self.lock:
                self.pending = {k: v for k, v in self.pending.items() if v[2] > time()}
                for key, record in self.pending.items():
                    if record[:2] == (session_id, fingerprint):
                        expires = record[2]
                        break
                else:
                    if len(self.pending) >= 64:
                        raise Problem(429, "approval_capacity")
                    key, expires = token_urlsafe(24), int(time()) + 120
                    self.pending[key] = (session_id, fingerprint, expires, False)
            return {"approval_id": key, "expires": expires, "destination": "local",
                    "provider_requests": 0, "plan_digest": fingerprint, "state": "awaiting_authorization",
                    "steps": [{"key": s.key, "tool": s.tool, "version": 1, "resource": s.resource,
                               **({"needs": list(s.needs), "parameter": s.parameter} if natural else {}),
                               "sha256": digest(s.raw) if s.raw else None} for s in plan.steps]}
        if (action != "execute" or set(body) != {"plan", "approval_id", "approve"}
                or type(body["approval_id"]) is not str or body["approve"] is not True and body["approve"] != "reuse"):
            raise Problem(400, "invalid_approval")
        key = body["approval_id"]
        with self.lock:
            record = self.pending.get(key)
            if (not record or record[:2] != (session_id, fingerprint) or record[2] <= time()
                    or not (record[3] or body["approve"] is True)):
                raise Problem(403, "task_denied")
            approved = self.pending[key] = (*record[:3], True)

        def current(identity, scope):
            if not authorized():
                return False
            with self.lock:
                return (identity, scope) == approved[:2] and self.pending.get(key) == approved

        grant = Grant(fingerprint, session_id, approved[2], current)
        try:
            result = engine.local_tasks.run(plan, grant, session_id,
                                            cancelled=lambda: engine.draining)
            grant.check(fingerprint, session_id)
        except PermissionError:
            raise Problem(403, "task_denied") from None
        except ToolRejected as exc:
            raise Problem(409, exc.code) from None
        return result | {"authorization_reused": record[3]}
