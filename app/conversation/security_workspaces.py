"""Owner-managed assessment records and deterministic, planning-only scope decisions."""
from dataclasses import asdict, dataclass
from app.security.redaction import redact_evidence
from .instructions import SKILLS, domain_instructions
from .vulnerability_records import cvss
from datetime import datetime, timezone
from hashlib import sha256
import ipaddress
import json
import os
import re

from . import assessment_lessons, assessment_reporting
from .artifact_adapters import MAX_ARTIFACT_BODY
from . import artifact_review, mcp_readonly
from .artifact_imports import attach, request_data, valid_evidence
from .assessment_guidance import FINDING_LIMIT, finding_handoff, finding_progress, methodology, summarize
from .finding_triage import assess, imported_observation
from .memory import PROJECT_SCOPE, memory_excerpt, words
from .reasoning import DEFENSIVE_REVIEW_SKILLS
from .retrieval import excerpt, json_bytes, pack_evidence
from .store import Problem, now, uid
from .vulnerability_intelligence import cached_evidence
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
CONTEXT_CANDIDATES = 40
CONTEXT_FLAGS = {"include_shared_knowledge", "include_public_intelligence", "include_evidence"}


def pack_project_rows(rows, budget):
    result = []
    for row in rows:
        if json_bytes(result + [row]) <= budget:
            result.append(row)
        if len(result) == 3:
            break
    return result


def project_excerpts(rows, terms, *, require_match=False):
    ranked = []
    seen = set()
    for row in rows:
        body = row["data"]["text"]
        identity = row["parent"], " ".join(body.casefold().split())
        if identity in seen:
            continue
        relevance = len(words(body) & terms)
        if require_match and not relevance:
            continue
        seen.add(identity)
        ranked.append((relevance, row))
    ranked.sort(key=lambda entry: (entry[0], entry[1]["seq"]), reverse=True)
    for _, row in ranked:
        data = row["data"]
        body, start, end = excerpt(data["text"], terms, 600)
        if not body:
            continue
        item = row | {"data": data | {"text": body}}
        if body != data["text"]:
            item.update(excerpt_start=start, excerpt_end=end)
        yield item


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


@dataclass
class EvidenceWindow:
    observations: list
    invalid: list
    unique: dict
    valid_rows: list
    snapshot: str
    complete: bool
    review: dict | None
    stale_review: bool
    review_id: str | None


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
        limits = TEXT_FIELDS[kind]
        if kind == "evidence" and isinstance(obj, dict) and "source" in obj:
            limits = limits | {"source": 200}
        data = fields(obj, limits, extra=extra)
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
                data["name"] = redact_evidence(data["name"])
                data["source"] = redact_evidence(data.get("source", data["name"]))
                data["text"] = redact_evidence(obj["text"])
                data["sha256"] = sha256(data["text"].encode()).hexdigest()
            ident = uid()
            db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                          VALUES(?,?,?,?,?,?)""", (project, ident, kind, parent, json.dumps(data), now()))
            return self._record(db, project, ident)

    def import_artifact(self, project, obj):
        target, kind, rows, source_sha256 = request_data(obj)
        with self.store.tx() as db:
            host = self._record(db, project, target, "target")["data"]["host"]
            matched = [(ordinal, row) for ordinal, row in enumerate(rows, 1)
                       if row.host is None or canonical_host(row.host) == host]
            if not matched:
                raise Problem(400, "no_matching_artifact_observations")
            result = attach(db, project, target, kind, matched, source_sha256)
            return result | {"skipped": len(rows) - len(matched)}

    @staticmethod
    def _attached(db, project, parent, kind, limit):
        return [record(row) for row in db.execute(
            """SELECT * FROM security_records WHERE project=? AND kind=? AND parent=?
               ORDER BY seq DESC LIMIT ?""", (project, kind, parent, limit))]

    def _evidence_window(self, db, project, ident, authorization):
        rows = self._attached(db, project, ident, "evidence", 41)
        facts, failed, seen, valid_rows = [], [], {}, []
        for row in rows[:40]:
            data = row["data"]
            if not valid_evidence(data):
                failed.append(row["id"])
                continue
            digest = data["sha256"]
            key = data.get("component_sha256", digest)
            fact = dict(id=row["id"], source=redact_evidence(data.get("source", data["name"])),
                        created=row["created"], sha256=digest, duplicate_of=seen.get(key),
                        excerpt=redact_evidence(data["text"])[:320])
            if "component_sha256" in data:
                fact["component_sha256"] = key
            if "source_sha256" in data:
                fact.update(source_sha256=data["source_sha256"], source_record=data["source_record"])
            if "reported" in data:
                fact["reported"] = data["reported"]
            facts.append(fact)
            valid_rows.append(row)
            seen.setdefault(key, row["id"])
        # Source display metadata is additive. Keep the approved review digest
        # stable across releases for the same redacted evidence and authorization.
        display_fields = {"source_sha256", "source_record", "reported"}
        snapshot_facts = [{key: value for key, value in row.items() if key not in display_fields}
                          for row in facts]
        snapshot = sha256(json.dumps([snapshot_facts, failed, authorization]).encode()).hexdigest()
        reviews = self._attached(db, project, ident, "review", 1)
        review = reviews[0]["data"] if reviews and reviews[0]["data"]["snapshot"] == snapshot else None
        return EvidenceWindow(facts, failed, seen, valid_rows, snapshot, len(rows) <= 40,
                              review, bool(reviews and review is None), reviews[0]['id'] if review else None)

    def _assessment_scope(self, db, project, target):
        for operation in ("assessment_plan", "evidence_review"):
            scope = self._scope(db, project, target, operation)
            if not scope["allowed"]:
                raise Problem(403, scope["reason"])
        return scope["authorization"]

    def _assessment_records(self, db, project, target, authorization):
        kind = self._project(db, project)["kind"]
        plans = self._attached(db, project, target, "plan", 1)
        plan = {"id": plans[0]["id"] if plans else None,
                "current": bool(plans and plans[0]["data"]["authorization"] == authorization)}
        return kind, plan, self._attached(db, project, target, "finding", FINDING_LIMIT + 1)

    def assessment_guidance(self, project, target, obj, memory, knowledge, *, planner=None):
        keys = obj.keys() if type(obj) is dict else ()
        flags = tuple(key for key in ("include_background", "include_lessons") if key in keys)
        if any(type(obj[key]) is not bool for key in flags):
            raise Problem(400, "invalid_workspace_record")
        query = fields(obj, {"query": 1000} if "query" in keys else {}, extra=flags).get("query", "")
        if any(obj.get(key) for key in flags) and not query:
            raise Problem(400, "invalid_workspace_record")
        query = redact_evidence(re.sub(PROJECT_SCOPE, " ", query, flags=re.I)).strip()
        lessons = None
        with self.store.tx(write=False) as db:
            authorization = self._assessment_scope(db, project, target)
            kind, plan, rows = self._assessment_records(db, project, target, authorization)
            evidence = {row["id"]: self._evidence_window(db, project, row["id"], authorization)
                        for row in rows[:FINDING_LIMIT]}
            tasks = planner.assessment_progress(db, project, target, authorization, evidence) if planner else {}
            findings = []
            for ident, window in evidence.items():
                progress = finding_progress(ident, window)
                findings.append(progress | {"handoff": finding_handoff(progress, tasks.get(ident))})
            method = methodology(kind, query)
            if obj.get("include_lessons") and query and not method["needs_focus"]:
                lessons = self._lesson_matches(db, project, target, authorization, query, method["specialization"])
        result = {
            "target": target, "authorization": authorization, "advisory_only": True,
            "methodology": method, "findings": findings, "plan": plan,
        } | summarize(findings, truncated=len(rows) > FINDING_LIMIT, current_plan=plan["current"])
        if lessons is not None:
            result["lessons"] = lessons
        if obj.get("include_background") and query and not method["needs_focus"]:
            result["background"] = self._background(project, query, memory, knowledge,
                                                    shared=True, intelligence=True)
            # A new grant makes the earlier evidence window stale; don't return mixed context.
            with self.store.tx(write=False) as db:
                if self._assessment_scope(db, project, target) != authorization:
                    raise Problem(409, "assessment_scope_changed")
        return result

    def _lesson_scope(self, db, project, finding):
        scope = self._scope(db, project, finding["parent"], "evidence_review")
        if not scope["allowed"]:
            raise Problem(403, scope["reason"])
        return scope["authorization"]

    def lesson_history(self, project, finding_id, after=0):
        with self.store.tx(write=False) as db:
            finding = self._record(db, project, finding_id, "finding")
            self._lesson_scope(db, project, finding)
            return [record(row) for row in db.execute("""SELECT * FROM security_records
                WHERE project=? AND parent=? AND kind=? AND seq>? ORDER BY seq LIMIT 50""",
                (project, finding_id, assessment_lessons.RECORD_KIND, after))]

    def save_lesson(self, project, finding_id, obj):
        rollback = type(obj) is dict and "restore_version" in obj
        withdraw = type(obj) is dict and obj.get("withdraw") is True
        limits = {"snapshot": 64, "reason": 240}
        if not withdraw:
            limits["expires"] = 20
        if not rollback and not withdraw:
            limits.update(skill=64, title=120, guidance=600)
        extra = ("approve", "base_version")
        if withdraw:
            extra += ("withdraw",)
        elif rollback:
            extra += ("restore_version",)
        options = fields(obj, limits, extra=extra)
        base = obj["base_version"]
        if (obj["approve"] is not True or type(base) is not int or not 0 <= base < 2**31
                or not re.fullmatch(r"[0-9a-f]{64}", options["snapshot"])):
            raise Problem(400, "invalid_lesson_approval")
        if rollback and (type(obj["restore_version"]) is not int or not 1 <= obj["restore_version"] < base):
            raise Problem(400, "invalid_lesson_version")
        with self.store.tx() as db:
            if not withdraw and expiry(options["expires"]) <= datetime.now(timezone.utc):
                raise Problem(400, "invalid_workspace_expiry")
            finding = self._record(db, project, finding_id, "finding")
            authorization = self._lesson_scope(db, project, finding)
            evidence = self._evidence_window(db, project, finding_id, authorization)
            if (evidence.snapshot != options["snapshot"] or not evidence.complete or evidence.invalid
                    or not evidence.unique or not evidence.review or evidence.review["outcome"] != "verified"):
                raise Problem(409, "verified_lesson_source_required")
            kind = assessment_lessons.RECORD_KIND
            latest = self._attached(db, project, finding_id, kind, 1)
            current = latest[0]["data"]["version"] if latest else 0
            if current != base:
                raise Problem(409, "lesson_version_changed")
            restored_from = None
            if withdraw:
                if not latest or latest[0]["data"].get("withdrawn"):
                    raise Problem(409, "lesson_version_changed")
                prior = latest[0]["data"]
                if prior["review"] != evidence.review_id or prior["authorization"] != authorization:
                    raise Problem(409, "verified_lesson_source_required")
                options.update({key: prior[key] for key in ("title", "guidance", "skill")})
                options.update(withdrawn=True, expires=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            if rollback:
                row = db.execute("""SELECT * FROM security_records
                    WHERE project=? AND parent=? AND kind=? AND json_extract(data,'$.version')=? LIMIT 1""",
                    (project, finding_id, kind, obj["restore_version"])).fetchone()
                if row is None:
                    raise Problem(404, "not_found")
                previous = record(row)
                if previous["data"].get("withdrawn"):
                    raise Problem(400, "invalid_lesson_version")
                restored_from = previous["id"]
                options.update({key: previous["data"][key] for key in ("title", "guidance", "skill")})
            skill = options["skill"]
            if skill not in DEFENSIVE_REVIEW_SKILLS or skill not in SKILLS.entries:
                raise Problem(400, "invalid_lesson_skill")
            try:
                for key in ("title", "guidance", "reason"):
                    options[key] = assessment_lessons.retained_text(options[key])
            except ValueError:
                raise Problem(400, "invalid_lesson_text") from None
            data = options | {"source": "owner-approved-assessment-lesson", "version": base + 1,
                              "skill_version": SKILLS.entries[skill]["version"],
                              "supersedes": latest[0]["id"] if latest else None, "restored_from": restored_from,
                              "review": evidence.review_id, "authorization": authorization}
            ident = uid()
            db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                          VALUES(?,?,?,?,?,?)""", (project, ident, kind, finding_id, json.dumps(data), now()))
            return self._record(db, project, ident)

    def _lesson_matches(self, db, project, target, authorization, query, focus):
        rows = [record(row) for row in db.execute("""SELECT l.* FROM security_records l
            JOIN security_records f ON f.id=l.parent AND f.project=l.project
            WHERE l.project=? AND l.kind=? AND f.kind='finding' AND f.parent=?
            AND json_extract(l.data,'$.authorization')=? AND json_extract(l.data,'$.expires')>?
            AND json_extract(l.data,'$.withdrawn') IS NULL
            AND NOT EXISTS (SELECT 1 FROM security_records newer WHERE newer.project=l.project
                AND newer.kind=l.kind AND newer.parent=l.parent AND newer.seq>l.seq)
            ORDER BY l.seq DESC LIMIT ?""",
            (project, assessment_lessons.RECORD_KIND, target, authorization,
             datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), assessment_lessons.CANDIDATE_LIMIT + 1))]
        matches, seen, sources = [], set(), []
        for row in assessment_lessons.rank(query, focus, rows[:assessment_lessons.CANDIDATE_LIMIT]):
            entry = row["data"]
            skill = SKILLS.entries.get(entry["skill"])
            key = entry["skill"], entry["guidance"].casefold()
            steps = assessment_lessons.workflow(entry["guidance"])
            if not skill or skill["version"] != entry["skill_version"] or (key in seen and not steps):
                continue
            evidence = self._evidence_window(db, project, row["parent"], authorization)
            if (not evidence.complete or evidence.invalid or not evidence.unique or not evidence.review
                    or evidence.review["outcome"] != "verified" or evidence.review_id != entry["review"]
                    or evidence.snapshot != entry["snapshot"]):
                continue
            item = assessment_lessons.excerpt(row)
            if steps and key in seen:
                sources.append((item, steps, set(evidence.unique)))
                continue
            if json_bytes(matches + [item]) <= assessment_lessons.BYTE_BUDGET:
                matches.append(item)
                if steps:
                    sources.append((item, steps, set(evidence.unique)))
                seen.add(key)
            if len(matches) >= assessment_lessons.RESULT_LIMIT:
                break
        result = {"source": "private_owner_lessons_not_findings", "items": matches,
                  "candidate_window_truncated": len(rows) > assessment_lessons.CANDIDATE_LIMIT}
        suggestion = assessment_lessons.proposal(sources)
        if suggestion and json_bytes(result | {"proposal": suggestion}) <= assessment_lessons.BYTE_BUDGET:
            result["proposal"] = suggestion
        return result

    def assessment(self, project, ident, decision=None, *, triage=False):
        with self.store.tx(write=decision is not None) as db:
            finding = self._record(db, project, ident, "finding")
            scope = self._scope(db, project, finding["parent"], "evidence_review")
            if not scope["allowed"]:
                raise Problem(403, scope["reason"])
            evidence = self._evidence_window(db, project, ident, scope["authorization"])
            return self._finding_assessment(db, project, finding, scope["authorization"], evidence,
                                            decision, triage=triage)

    def _finding_assessment(self, db, project, finding, authorization, evidence, decision=None, *, triage=False):
        ident = finding["id"]
        facts, failed, seen = evidence.observations, evidence.invalid, evidence.unique
        snapshot, complete, review = evidence.snapshot, evidence.complete, evidence.review
        own_text, own_imports = [], []
        if triage:
            for row in evidence.valid_rows:
                own_text.append(row["data"]["text"])
                if observation := imported_observation(finding, row):
                    own_imports.append(observation)
        if decision is not None:
            data = fields(decision, {"snapshot": 64, "outcome": 20, "reason": 1000},
                          extra=("approve", "cvss_score", "cvss_version"))
            if decision["approve"] is not True or data["outcome"] not in ("verified", "false_positive", "inconclusive"):
                raise Problem(400, "invalid_review")
            if data["snapshot"] != snapshot or (data["outcome"] == "verified" and
                                                 (not complete or failed or not seen)):
                raise Problem(409, "evidence_review_required")
            score = decision["cvss_score"]
            version = decision["cvss_version"]
            risk = cvss("", score, version, "owner review") if score is not None else None
            if (score is not None and risk is None) or (score is None and version is not None):
                raise Problem(400, "invalid_cvss")
            review = data | {"reason": redact_evidence(data["reason"]), "authorization": authorization,
                             "risk": asdict(risk) if risk else None}
            db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                          VALUES(?,?,?,?,?,?)""", (project, uid(), "review", ident, json.dumps(review), now()))
        related, other_imports = [], []
        others = self._attached(db, project, finding["parent"], "finding", 21 if triage else 20)
        candidates_complete = len(others) <= 20
        for other in others[:20]:
            if other["id"] == ident:
                continue
            candidates = self._attached(db, project, other["id"], "evidence", 11 if triage else 10)
            candidates_complete &= len(candidates) <= 10
            matched = False
            for item in candidates[:10]:
                if not valid_evidence(item["data"]):
                    continue
                if triage and (observation := imported_observation(other, item)):
                    other_imports.append(observation)
                key = item["data"].get("component_sha256", item["data"]["sha256"])
                if key in seen and not matched:
                    related.append(dict(finding=other["id"], evidence=item["id"], matches=seen[key]))
                    matched = True
                    if not triage:
                        break
        profile = "bug-bounty" if self._project(db, project)["kind"] == "bug_bounty" else "penetration-testing"
        report = dict(finding=ident, hypothesis=redact_evidence(finding["data"]["description"]),
                      observations=facts, integrity_failures=failed, complete=complete, related=related,
                      snapshot=snapshot, status=review["outcome"] if review else "unreviewed",
                      confidence="owner_verified" if review and review["outcome"] == "verified"
                      else "limited" if seen and not failed else "insufficient",
                      review=review, guidance=domain_instructions(profile))
        if triage:
            report["triage"] = assess(finding, own_text, own_imports, other_imports, review,
                                      complete and candidates_complete and not failed)
        return report

    def report_export(self, project, target, obj, knowledge, *, finalize=False):
        limits = {"snapshot": 64} if finalize else {}
        if type(obj) is dict and "reference_query" in obj:
            limits["reference_query"] = 1000
        options = fields(obj, limits, extra=("approve",) if finalize else ())
        if finalize and (obj["approve"] is not True or not re.fullmatch(r"[0-9a-f]{64}", options["snapshot"])):
            raise Problem(400, "invalid_report_approval")
        with self.store.tx(write=finalize) as db:
            authorization = self._assessment_scope(db, project, target)
            kind, plan, rows = self._assessment_records(db, project, target, authorization)
            coverage, sections = [], []
            recommendations, eligible_related = {}, set()
            for finding in rows[:FINDING_LIMIT]:
                ident = finding["id"]
                evidence = self._evidence_window(db, project, ident, authorization)
                coverage.append(finding_progress(ident, evidence))
                assessed = self._finding_assessment(db, project, finding, authorization, evidence, triage=True)
                sections.append(assessment_reporting.finding_section(finding, assessed))
                recommendations[ident] = assessed["triage"]["recommendations"]
                if evidence.complete and not evidence.invalid and assessed["status"] != "false_positive":
                    eligible_related.add(ident)
            assessment_reporting.link_remediation(sections, recommendations, eligible_related)
            refs = []
            if query := options.get("reference_query"):
                query = redact_evidence(re.sub(PROJECT_SCOPE, " ", query, flags=re.I)).strip()
                if query:
                    packed = knowledge.context(query, limit=3, budget=2200, bundled_only=True)
                    refs = assessment_reporting.pack_sources(json.loads(packed))
            progress = summarize(coverage, truncated=len(rows) > FINDING_LIMIT, current_plan=plan["current"])
            progress["methodology"] = methodology(kind, "")
            host = self._record(db, project, target, "target")["data"]["host"]
            scope = {"workspace_id": project, "target_id": target, "target_host": host,
                     "authorization_id": authorization,
                     "plan_id": plan["id"], "plan_current": plan["current"]}
            result = assessment_reporting.render(assessment_reporting.build(kind, scope, progress, sections, refs))
            result["approval"] = None
            if not finalize:
                result["markdown"] = "> DRAFT: not owner-approved.\n\n" + result["markdown"]
                return result
            if result["snapshot"] != options["snapshot"]:
                raise Problem(409, "report_snapshot_changed")
            if self._assessment_scope(db, project, target) != authorization:
                raise Problem(409, "assessment_scope_changed")
            receipt = db.execute("""SELECT id, created FROM security_records
                WHERE project=? AND parent=? AND kind='report_approval'
                AND json_extract(data,'$.snapshot')=? ORDER BY seq DESC LIMIT 1""",
                (project, target, result["snapshot"])).fetchone()
            if receipt is None:
                data = {"snapshot": result["snapshot"], "authorization": authorization, "template": kind}
                ident, created = uid(), now()
                db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                              VALUES(?,?,'report_approval',?,?,?)""",
                           (project, ident, target, json.dumps(data), created))
                receipt = {"id": ident, "created": created}
            result["approval"] = dict(receipt)
            result["markdown"] = (f"> Owner approved locally. Approval record: {receipt['id']}.\n\n"
                                  + result["markdown"])
        return result

    def references(self, project, report, memory, knowledge):
        query_text = report["hypothesis"][:1000].strip()
        if not query_text:
            raise Problem(400, "empty_reference_query")
        refs = self.context(project, {"query": query_text, "include_shared_knowledge": True,
                                   "include_public_intelligence": True}, memory, knowledge)
        # Display labels such as K1 are request-local. Keep the exact source
        # identity and revision so a later capability can check this handoff.
        fields_by_category = {
            "memory": ("topic", "version", "updated"),
            "knowledge": ("document", "chunk_id", "name", "version", "updated"),
            "notes": ("created",),
            "intelligence": ("document", "chunk_id", "name", "version"),
        }
        packed = {}
        for category, metadata in fields_by_category.items():
            packed[category] = []
            for row in refs[category]:
                item = dict(source=redact_evidence(str(row.get("citation") or row.get("id", ""))),
                            excerpt=redact_evidence(str(row.get("body") or row.get("content") or
                                                       row.get("data", {}).get("text", "")))[:320])
                for key in metadata:
                    if (value := row.get(key)) is not None:
                        item[key] = redact_evidence(value) if isinstance(value, str) else value
                packed[category].append(item)
        return packed

    @staticmethod
    def _background(project, query, memory, knowledge, *, shared, intelligence):
        result = {
            "memory": pack_project_rows((memory_excerpt(row) for row in memory.search(query, project, limit=6)), 2600),
            "knowledge": json.loads(knowledge.context(query, limit=3, budget=2200)) if shared else [],
        }
        if intelligence:
            result["intelligence"] = pack_evidence(cached_evidence(query, 2), 2, 1600)
        return result

    def context(self, project, obj, memory, knowledge):
        extras = CONTEXT_FLAGS & obj.keys() if type(obj) is dict else ()
        query = fields(obj, {"query": 1000}, extra=extras)["query"]
        if "include_shared_knowledge" not in extras or any(type(obj[key]) is not bool for key in extras):
            raise Problem(400, "invalid_workspace_record")
        query = re.sub(PROJECT_SCOPE, " ", query, flags=re.I)
        terms = words(query)
        with self.store.tx(write=False) as db:
            self._project(db, project)
            def recent(kind):
                return [record(row) for row in db.execute(
                    """SELECT * FROM security_records WHERE project=? AND kind=?
                       ORDER BY seq DESC LIMIT ?""", (project, kind, CONTEXT_CANDIDATES))]
            notes = recent("context")
            evidence = recent("evidence") if obj.get("include_evidence") else []
        response = {
            "project": project,
            "notes": pack_project_rows(project_excerpts(notes, terms), 3200),
        } | self._background(project, query, memory, knowledge, shared=obj["include_shared_knowledge"],
                             intelligence=obj.get("include_public_intelligence", False))
        if obj.get("include_evidence"):
            response["evidence"] = pack_project_rows(project_excerpts(evidence, terms, require_match=True), 1900)
        return response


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
    if method == "GET" and resource == "artifact_import":
        return handler.reply(200, workspaces.history(project, cursor(query, "after", 19), resource))
    if resource in RECORD_KINDS:
        if method == "GET":
            return handler.reply(200, workspaces.history(project, cursor(query, "after", 19), resource))
        if method == "POST" and not query:
            return handler.reply(201, workspaces.add(project, resource, handler.body()))
    if item := re.fullmatch(r"findings/(" + ID + r")/lessons", resource or ""):
        if method == "GET":
            return handler.reply(200, workspaces.lesson_history(project, item[1], cursor(query, "after", 19)))
        if method == "POST" and not query:
            return handler.reply(201, workspaces.save_lesson(project, item[1], handler.body()))
    if not query:
        if method == "GET" and resource is None:
            return handler.reply(200, workspaces.project(project))
        if method == "GET" and (item := re.fullmatch(r"records/(" + ID + ")", resource or "")):
            return handler.reply(200, workspaces.get(project, item[1]))
        if resource == "mcp" and method == "GET":
            workspaces.project(project)
            return handler.reply(200, {"servers": [server.descriptor() for server in engine.mcp_servers
                                                   if server.workspace == project]})
        if resource in ("mcp/discover", "mcp/read") and method == "POST":
            workspaces.project(project)
            args = handler.body(mcp_readonly.MAX_REQUEST)
            return handler.reply(200, mcp_readonly.run(engine, project, resource.split("/")[-1], args,
                                                       handler.authorize, handler.correlation, handler.connection))
        if resource == "artifacts/review" and method == "POST":
            workspaces.project(project)
            args = handler.body(artifact_review.MAX_BODY)
            return handler.reply(200, artifact_review.review(engine, project, args, handler.authorize))
        if resource == "artifacts/import" and method == "POST":
            result = workspaces.import_artifact(project, handler.body(MAX_ARTIFACT_BODY))
            return handler.reply(200 if result["duplicate"] else 201, result)
        if method == "GET" and (item := re.fullmatch(r"findings/(" + ID + ")/tasks", resource or "")):
            return handler.reply(200, engine.planner.list_for_finding(project, item[1]))
        if resource == "tasks" and method == "POST":
            return handler.reply(201, engine.planner.create(project, handler.body()))
        if task := re.fullmatch(r"tasks/(" + ID + r")(?:/(approve|resume|advance|automate|pause|cancel))?", resource or ""):
            if method == "GET" and task[2] is None:
                return handler.reply(200, engine.planner.action(project, task[1], "status", {}))
            if method == "POST" and task[2]:
                return handler.reply(200, engine.planner.action(project, task[1], task[2], handler.body()))
        if item := re.fullmatch(r"findings/(" + ID + r")/(report|review|references)", resource or ""):
            if method == "GET" and item[2] == "report":
                return handler.reply(200, workspaces.assessment(project, item[1], triage=True))
            if method == "POST" and item[2] == "references":
                report = workspaces.assessment(project, item[1])
                return handler.reply(200, workspaces.references(project, report, engine.memory, engine.knowledge))
            if method == "POST" and item[2] == "review":
                body = handler.body()
                if type(body) is not dict:
                    raise Problem(400, "invalid_review")
                return handler.reply(201, workspaces.assessment(project, item[1], body))
        if method == "POST" and (item := re.fullmatch(
                r"targets/(" + ID + r")/report/(draft|finalize)", resource or "")):
            result = workspaces.report_export(project, item[1], handler.body(), engine.knowledge,
                                              finalize=item[2] == "finalize")
            return handler.reply(200, result)
        if method == "POST" and (item := re.fullmatch(r"targets/(" + ID + r")/assessment", resource or "")):
            return handler.reply(200, workspaces.assessment_guidance(project, item[1], handler.body(),
                                                                    engine.memory, engine.knowledge,
                                                                    planner=engine.planner))
        if method == "POST" and resource == "scope":
            return handler.reply(200, workspaces.scope(project, handler.body()))
        if method == "POST" and resource == "context/resolve":
            return handler.reply(200, workspaces.context(project, handler.body(), engine.memory, engine.knowledge))
    raise Problem(404, "not_found")
