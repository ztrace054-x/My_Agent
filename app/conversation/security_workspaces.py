"""Owner-managed assessment records and deterministic, planning-only scope decisions."""
from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import json
import os
import re

from .store import Problem, now, uid
from .tool_policy import ToolPolicy

PROJECT_KINDS = ("pentest", "bug_bounty")
OPERATIONS = ("assessment_plan", "evidence_review")
POLICY = ToolPolicy(OPERATIONS)
ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
TEXT_FIELDS = {
    "context": {"text": 8000},
    "target": {"host": 253},
    "authorization": {"target": 36, "written_permission": 8000, "rules_of_engagement": 8000,
                      "expires": 20},
    "revocation": {"target": 36, "reason": 1000},
    "plan": {"target": 36, "title": 200, "notes": 8000},
    "finding": {"target": 36, "title": 200, "description": 8000},
    "evidence": {"finding": 36, "name": 200, "text": 8000},
}
RECORD_KINDS = frozenset(TEXT_FIELDS)


def fields(obj, limits, *, extra=()):
    if type(obj) is not dict or set(obj) != set(limits).union(extra):
        raise Problem(400, "invalid_workspace_record")
    result = {}
    for key, limit in limits.items():
        value = obj[key]
        if type(value) is not str or not value.strip() or len(value) > limit:
            raise Problem(400, "invalid_workspace_record")
        try:
            value.encode("utf-8")
        except UnicodeError:
            raise Problem(400, "invalid_workspace_record") from None
        if "\0" in value:
            raise Problem(400, "invalid_workspace_record")
        result[key] = value.strip()
    return result


def canonical_host(host):
    try:
        if "%" not in host:
            return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    host = host.lower().removesuffix(".")
    labels = host.split(".")
    if (len(labels) < 2 or not all(HOST_LABEL.fullmatch(label) for label in labels)
            or not any(char.isalpha() for char in labels[-1])):
        raise Problem(400, "invalid_workspace_target")
    return host


def expiry(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise Problem(400, "invalid_workspace_expiry")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise Problem(400, "invalid_workspace_expiry") from None


def record(row):
    return dict(id=row["id"], project=row["project"], kind=row["kind"], parent=row["parent"],
                seq=row["seq"], created=row["created"], data=json.loads(row["data"]))


class PlanningAuthority:
    def __init__(self, owner, target, operations):
        self.owner = owner
        self.target = target
        self.operations = operations

    def permits(self, owner_id, tool, operation_id):
        return owner_id == self.owner and operation_id == self.target and tool in self.operations


class Workspaces:
    def __init__(self, store):
        self.store = store

    def create(self, obj):
        data = fields(obj, {"kind": 20, "name": 200})
        if data["kind"] not in PROJECT_KINDS:
            raise Problem(400, "invalid_workspace_kind")
        project = dict(id=uid(), created=now(), **data)
        with self.store.tx() as db:
            db.execute("INSERT INTO security_projects(id,kind,name,created) VALUES(:id,:kind,:name,:created)", project)
        return project

    def projects(self, offset=0):
        with self.store.tx(write=False) as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM security_projects ORDER BY created DESC,id DESC LIMIT 50 OFFSET ?", (offset,))]

    @staticmethod
    def _project(db, project):
        row = db.execute("SELECT * FROM security_projects WHERE id=?", (project,)).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        return dict(row)

    def project(self, project):
        with self.store.tx(write=False) as db:
            return self._project(db, project)

    @staticmethod
    def _record(db, project, ident, kind=None):
        row = db.execute("SELECT * FROM security_records WHERE project=? AND id=?", (project, ident)).fetchone()
        if row is None or (kind is not None and row["kind"] != kind):
            raise Problem(404, "not_found")
        return record(row)

    def get(self, project, ident):
        with self.store.tx(write=False) as db:
            return self._record(db, project, ident)

    def history(self, project, after=0, kind=None):
        with self.store.tx(write=False) as db:
            self._project(db, project)
            if kind is None:
                rows = db.execute("""SELECT seq,id,kind,parent,created FROM security_records
                                     WHERE project=? AND seq>? ORDER BY seq LIMIT 50""", (project, after))
                return [dict(row) for row in rows]
            rows = db.execute("""SELECT * FROM security_records
                                 WHERE project=? AND kind=? AND seq>? ORDER BY seq LIMIT 50""",
                              (project, kind, after))
            return [record(row) for row in rows]

    def _scope(self, db, project, target, operation):
        self._record(db, project, target, "target")
        row = db.execute("""SELECT * FROM security_records WHERE project=? AND parent=?
                           AND kind IN ('authorization','revocation') ORDER BY seq DESC LIMIT 1""",
                         (project, target)).fetchone()
        if row is None or row["kind"] != "authorization":
            return dict(allowed=False, reason="authorization_required")
        data = json.loads(row["data"])
        if expiry(data["expires"]) <= datetime.now(timezone.utc):
            return dict(allowed=False, reason="authorization_expired")
        owner = str(os.getuid())
        authority = PlanningAuthority(owner, target, data["operations"])
        decision = POLICY.authorize(operation, owner, target, authority)
        if not decision.allowed:
            return dict(allowed=False, reason="operation_out_of_scope")
        return dict(allowed=True, reason="planning_scope_confirmed", authorization=row["id"])

    def scope(self, project, obj):
        data = fields(obj, {"target": 36, "operation": 40})
        with self.store.tx(write=False) as db:
            return self._scope(db, project, data["target"], data["operation"])

    def add(self, project, kind, obj):
        extra = ("operations", "approve") if kind == "authorization" else ()
        data = fields(obj, TEXT_FIELDS[kind], extra=extra)
        with self.store.tx() as db:
            self._project(db, project)
            parent = data.get("target") or data.get("finding")
            if parent:
                self._record(db, project, parent, "finding" if kind == "evidence" else "target")
            if kind == "target":
                data["host"] = canonical_host(data["host"])
                if db.execute("""SELECT 1 FROM security_records WHERE project=? AND kind='target'
                                 AND json_extract(data,'$.host')=?""", (project, data["host"])).fetchone():
                    raise Problem(409, "workspace_target_exists")
            elif kind == "authorization":
                operations = obj["operations"]
                if (obj["approve"] is not True or type(operations) is not list
                        or not 1 <= len(operations) <= len(OPERATIONS)
                        or any(op not in OPERATIONS for op in operations)
                        or len(set(operations)) != len(operations)):
                    raise Problem(400, "invalid_workspace_authorization")
                if expiry(data["expires"]) <= datetime.now(timezone.utc):
                    raise Problem(400, "invalid_workspace_expiry")
                data["operations"] = operations
            elif kind == "plan":
                scope = self._scope(db, project, parent, "assessment_plan")
                if not scope["allowed"]:
                    raise Problem(403, scope["reason"])
                data["authorization"] = scope["authorization"]
            elif kind == "evidence":
                data["text"] = obj["text"]
                data["sha256"] = sha256(data["text"].encode()).hexdigest()
            ident = uid()
            db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                          VALUES(?,?,?,?,?,?)""", (project, ident, kind, parent, json.dumps(data), now()))
            return self._record(db, project, ident)

    def context(self, project, obj, memory, knowledge):
        query = fields(obj, {"query": 1000}, extra=("include_shared_knowledge",))["query"]
        include_knowledge = obj["include_shared_knowledge"]
        if type(include_knowledge) is not bool:
            raise Problem(400, "invalid_workspace_record")
        with self.store.tx(write=False) as db:
            self._project(db, project)
            notes = [record(row) for row in db.execute(
                """SELECT * FROM security_records WHERE project=? AND kind='context'
                   ORDER BY seq DESC LIMIT 3""", (project,))]
        return {
            "project": project,
            "notes": notes,
            "memory": [{key: row[key] for key in ("id", "topic", "content")}
                       for row in memory.search(query, project, limit=3)],
            "knowledge": json.loads(knowledge.context(query, limit=3)) if include_knowledge else [],
        }


def cursor(query, name, digits):
    if not query:
        return 0
    match = re.fullmatch(name + r"=([0-9]{1," + str(digits) + r"})", query)
    if match is None or int(match[1]) > 2**63 - 1:
        raise Problem(400, "invalid_page")
    return int(match[1])


def route(handler, engine, path, query):
    """Called only after existing API request and owner-session checks."""
    workspaces = Workspaces(engine.store)
    method = handler.command
    if path == "workspaces":
        if method == "GET":
            return handler.reply(200, workspaces.projects(cursor(query, "offset", 9)))
        if method == "POST" and not query:
            return handler.reply(201, workspaces.create(handler.body()))
    match = re.fullmatch(r"workspaces/(" + ID + r")(?:/(.*))?", path)
    if match is None:
        raise Problem(404, "not_found")
    project, resource = match.groups()
    if method == "GET" and resource == "history":
        return handler.reply(200, workspaces.history(project, cursor(query, "after", 19)))
    if resource in RECORD_KINDS:
        if method == "GET":
            return handler.reply(200, workspaces.history(project, cursor(query, "after", 19), resource))
        if method == "POST" and not query:
            return handler.reply(201, workspaces.add(project, resource, handler.body()))
    if not query:
        if method == "GET" and resource is None:
            return handler.reply(200, workspaces.project(project))
        if method == "GET" and (item := re.fullmatch(r"records/(" + ID + ")", resource or "")):
            return handler.reply(200, workspaces.get(project, item[1]))
        if method == "POST" and resource == "scope":
            return handler.reply(200, workspaces.scope(project, handler.body()))
        if method == "POST" and resource == "context/resolve":
            return handler.reply(200, workspaces.context(project, handler.body(), engine.memory, engine.knowledge))
    raise Problem(404, "not_found")
