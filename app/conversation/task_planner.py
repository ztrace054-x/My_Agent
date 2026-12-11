"""Owner-stepped local plans with transactional reservations and durable checkpoints."""
from hashlib import sha256
import json
from threading import BoundedSemaphore
from time import time

from .instructions import SKILLS
from .retrieval import json_bytes
from .security_workspaces import Workspaces, fields
from .store import Problem, now, uid

GOALS = {"review_evidence": "evidence-assessment", "research_remediation": "remediation-guidance"}
TTL = 600
MAX_TASKS = 32
MAX_BYTES = 32768
TERMINAL = {"completed", "cancelled", "failed", "expired"}


def review_digest(review):
    return sha256(json.dumps(review, sort_keys=True).encode()).hexdigest() if review else None


def next_pending(plan):
    return next((step for step in plan["steps"] if step["state"] == "pending"), None)


def stop(plan, state, error=None):
    plan["state"] = state
    if error:
        plan["error"] = error
    for step in plan["steps"]:
        if step["state"] == "running" and state == "failed":
            step["state"] = "failed"
        elif step["state"] in ("pending", "running"):
            step["state"] = "cancelled" if state == "cancelled" else "skipped"


class TaskPlanner:
    def __init__(self, store, memory, knowledge):
        self.ws = Workspaces(store)
        self.memory = memory
        self.knowledge = knowledge
        self.instance = uid()
        self.workers = BoundedSemaphore(4)
        with store.tx() as db:
            self._expire(db)
            for row in db.execute("""SELECT * FROM agent_tasks WHERE expires>?
                                     AND active=1""", (time(),)).fetchall():
                plan = json.loads(row["plan"])
                outputs = json.loads(row["checkpoints"])
                if plan["state"] == "running":
                    stop(plan, "failed", "task_step_outcome_unknown")
                    outputs.clear()
                else:
                    plan.update(state="interrupted", generation=uid())
                db.execute("UPDATE agent_tasks SET owner=?, plan=?, checkpoints=?, active=? WHERE id=?",
                           (self.instance, json.dumps(plan), json.dumps(outputs), plan["state"] not in TERMINAL, plan["id"]))

    def _authority(self, db, project, target):
        grants = []
        for op in ("assessment_plan", "evidence_review"):
            scope = self.ws._scope(db, project, target, op)
            if not scope["allowed"]:
                raise Problem(403, scope["reason"])
            grants.append(scope["authorization"])
        return grants

    @staticmethod
    def _save(db, plan, outputs):
        db.execute("UPDATE agent_tasks SET plan=?, checkpoints=?, active=? WHERE id=? AND project=?",
                   (json.dumps(plan), json.dumps(outputs), plan["state"] not in TERMINAL, plan["id"], plan["project"]))

    def _expire(self, db):
        for row in db.execute("""SELECT plan FROM agent_tasks WHERE expires<=?
                                 AND active=1""", (time(),)).fetchall():
            plan = json.loads(row["plan"])
            stop(plan, "expired")
            self._save(db, plan, {})

    def create(self, project, body):
        data = fields(body, {"finding": 36, "goal": 32})
        skill = GOALS.get(data["goal"])
        if not skill:
            raise Problem(400, "unsupported_task_goal")
        capabilities = ["inspect_evidence"]
        if data["goal"] == "research_remediation":
            capabilities.append("retrieve_references")
        capabilities.append("synthesize")
        steps = [dict(capability=name, depends_on=capabilities[:i], state="pending")
                 for i, name in enumerate(capabilities)]
        with self.ws.store.tx() as db:
            target = self.ws._record(db, project, data["finding"], "finding")["parent"]
            grants = self._authority(db, project, target)
            self._expire(db)
            if db.execute("SELECT count(*) FROM agent_tasks WHERE expires>?", (time(),)).fetchone()[0] >= MAX_TASKS:
                raise Problem(429, "task_capacity")
            expires = time() + TTL
            plan = dict(id=uid(), project=project, target=target, **data, skill=skill, steps=steps,
                        state="awaiting_approval", result=None, expires=expires, attempts=0,
                        step_budget=len(steps), output_bytes=0, byte_budget=len(steps)*MAX_BYTES)
            db.execute("INSERT INTO agent_tasks(id,project,finding,owner,expires,plan,grants,checkpoints) VALUES (?,?,?,?,?,?,?,?)",
                       (plan["id"], project, data["finding"], self.instance, expires,
                        json.dumps(plan), json.dumps(grants), "{}"))
        return plan

    def list_for_finding(self, project, finding):
        with self.ws.store.tx() as db:
            target = self.ws._record(db, project, finding, "finding")["parent"]
            grants = self._authority(db, project, target)
            self._expire(db)
            return [json.loads(row[0]) for row in db.execute(
                """SELECT json_remove(plan,'$.result') FROM agent_tasks WHERE project=? AND finding=?
                   AND grants=? ORDER BY rowid DESC LIMIT 32""", (project, finding, json.dumps(grants)))]

    def productivity_progress(self, db, project, epoch, *, completed_only=False):
        """Return only safe state metadata for currently authorized durable plans."""
        rows = db.execute("""SELECT id,finding,grants,json_extract(plan,'$.target') AS target,
                   json_extract(plan,'$.result.snapshot') AS snapshot,
                   json_extract(plan,'$.result.review_digest') AS review_digest,
                   json_extract(plan,'$.result.status') AS result_status,
                   json_extract(plan,'$.state') AS state,json_extract(plan,'$.goal') AS goal
                   FROM agent_tasks WHERE project=? AND expires>?
                   AND (?=0 OR json_extract(plan,'$.state')='completed')
                   ORDER BY rowid DESC LIMIT 13""", (project, epoch, completed_only)).fetchall()
        tasks = []
        for row in rows[:12]:
            try:
                grants = self._authority(db, project, row["target"])
            except Problem as error:
                if error.status not in (403, 404):
                    raise
                continue
            if json.loads(row["grants"]) == grants:
                summary = {key: row[key] for key in ("id", "state", "goal")}
                if row["state"] == "completed":
                    summary["freshness"] = self._result_freshness(db, project, row, grants[1])
                tasks.append(summary)
        return {"records": tasks, "truncated": len(rows) > 12}

    def _result_freshness(self, db, project, task, authorization):
        # Reuse the exact assessment window, without pulling result prose or
        # background references into this projection.
        window = self.ws._evidence_window(db, project, task["finding"], authorization)
        if task["snapshot"] != window.snapshot:
            return "stale"
        if task["review_digest"] and task["review_digest"] != review_digest(window.review):
            return "stale"
        if (task["goal"] == "review_evidence" and task["review_digest"]
                and task["result_status"] == "verified"
                and window.review and window.review["outcome"] == "verified"
                and window.complete and not window.invalid and window.unique):
            return "current_verified"
        return "unverified"

    def assessment_progress(self, db, project, target, authorization, evidence):
        """One bounded, read-only projection; never load task outputs or mutate expiry."""
        if not evidence:
            return {}
        placeholders = ",".join("?" for _ in evidence)
        # Assessment scope has already required the same latest grant for both
        # operations in this transaction. Compare both saved grant slots.
        rows = db.execute(f"""
            SELECT id, finding, json_remove(plan,'$.result') AS summary,
                   json_extract(checkpoints,'$.inspect_evidence.snapshot') AS snapshot,
                   json_extract(checkpoints,'$.inspect_evidence.review') AS review
            FROM agent_tasks WHERE project=? AND finding IN ({placeholders})
               AND json_extract(plan,'$.target')=? AND grants=? AND expires>? AND active=1
            ORDER BY rowid DESC LIMIT ?
        """, (project, *evidence, target, json.dumps([authorization, authorization]), time(), MAX_TASKS))
        result = {}
        for row in rows:
            finding = row["finding"]
            if finding in result:
                continue
            plan = json.loads(row["summary"])
            window = evidence[finding]
            prior_review = json.loads(row["review"]) if row["review"] is not None else None
            result[finding] = {
                "id": row["id"], "state": plan["state"], "goal": plan["goal"],
                "next_capability": (next_pending(plan) or {}).get("capability"),
                "checkpoint_reason": plan.get("checkpoint_reason"),
                "checkpoint_changed": row["snapshot"] is not None and
                    (row["snapshot"] != window.snapshot or prior_review != window.review),
            }
        return result

    @staticmethod
    def _row(db, project, ident):
        row = db.execute("SELECT * FROM agent_tasks WHERE project=? AND id=?", (project, ident)).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        return row

    def action(self, project, ident, action, body):
        if action == "automate":
            return self._automate(project, ident, body)
        if action != "advance":
            return self._action(project, ident, action, body)
        if not self.workers.acquire(blocking=False):
            raise Problem(429, "task_worker_capacity")
        try:
            return self._action(project, ident, action, body)
        finally:
            self.workers.release()

    def _automate(self, project, ident, body):
        plan = self._action(project, ident, "status", {})
        pending = [step["capability"] for step in plan["steps"] if step["state"] == "pending"]
        generation = {"generation": plan["generation"]} if "generation" in plan else {}
        steps = body.get("steps") if type(body) is dict else None
        if (type(steps) is not list or not 1 <= len(steps) <= 2 or body.get("approve") is not True
                or body != {"approve": True, "steps": steps, **generation}
                or any(name not in ("inspect_evidence", "retrieve_references") for name in steps)):
            raise Problem(400, "invalid_workflow_approval")
        if plan["state"] != "ready" or steps != pending[:len(steps)]:
            raise Problem(409, "task_state_conflict")
        approval = dict(id=uid(), at=now(), steps=steps)
        if not self.workers.acquire(blocking=False):
            raise Problem(429, "task_worker_capacity")
        try:
            for name in steps:
                plan = self._action(project, ident, "advance", {"step": name, **generation}, approval)
                if plan["state"] != "ready":
                    break
            return plan
        finally:
            self.workers.release()

    def _action(self, project, ident, action, body, approval=None):
        with self.ws.store.tx() as db:
            self._expire(db)
            row = self._row(db, project, ident)
            plan = json.loads(row["plan"])
            if action == "cancel" and body == {}:
                if plan["state"] not in TERMINAL:
                    stop(plan, "cancelled")
                    self._save(db, plan, {})
                return {"id": ident, "state": plan["state"]}
            grants = json.loads(row["grants"])
            if self._authority(db, project, plan["target"]) != grants:
                raise Problem(403, "task_authorization_changed")
            if action == "status":
                return plan
            if row["owner"] != self.instance:
                raise Problem(409, "task_state_conflict")
            outputs = json.loads(row["checkpoints"])
            generation = {"generation": plan["generation"]} if "generation" in plan else {}
            if action == "pause":
                if body != generation or plan["state"] not in ("running", "ready"):
                    raise Problem(409, "task_state_conflict")
                plan["pause_requested"] = True
                if plan["state"] == "ready":
                    plan.update(state="paused", generation=uid())
                self._save(db, plan, outputs)
                return plan
            if action in ("approve", "resume"):
                if type(body) is not dict or body.get("approve") is not True:
                    raise Problem(400, "invalid_task_action")
                expected = ("awaiting_approval",) if action == "approve" else ("interrupted", "paused")
                if plan["state"] not in expected or body != {"approve": True, **generation}:
                    raise Problem(409, "task_state_conflict")
                if action == "resume" and "inspect_evidence" in outputs:
                    # Reject invalidated prerequisites before promising readiness or
                    # reserving the next attempt. Advance still rechecks live inputs.
                    report = outputs["inspect_evidence"]
                    window = self.ws._evidence_window(db, project, plan["finding"], grants[1])
                    if (report["snapshot"] != window.snapshot or report["review"] != window.review
                            or report["complete"] != window.complete):
                        raise Problem(409, "task_evidence_changed")
                    if time() >= row["expires"]:
                        raise Problem(409, "task_stopped")
                plan.pop("pause_requested", None)
                plan["state"] = "ready"
                self._save(db, plan, outputs)
                return plan
            if action != "advance" or type(body) is not dict or "step" not in body:
                raise Problem(400, "invalid_task_action")
            step = next_pending(plan)
            if (plan["state"] != "ready" or not step or body != {"step": step["capability"], **generation}
                    or any(dep not in outputs for dep in step["depends_on"])
                    or plan["attempts"] >= plan["step_budget"]):
                raise Problem(409, "task_state_conflict")
            name = step["capability"]
            if approval and name == "retrieve_references" and not self._certain(outputs["inspect_evidence"]):
                raise Problem(409, "task_review_required")
            step.update(started=now(), authorization=grants[0], mode="workflow" if approval else "owner")
            if approval:
                step["approval"] = approval
            step["state"] = plan["state"] = "running"
            plan["attempts"] += 1
            self._save(db, plan, outputs)

        try:
            output = self._execute(project, plan, name, outputs)
            size = json_bytes(output)
            if size > MAX_BYTES or plan["output_bytes"] + size > plan["byte_budget"]:
                raise Problem(413, "task_output_budget")
            with self.ws.store.tx() as db:
                row = self._row(db, project, ident)
                if (row["owner"] != self.instance or json.loads(row["plan"])["state"] != "running"
                        or time() >= row["expires"]):
                    raise Problem(409, "task_stopped")
                if self._authority(db, project, plan["target"]) != grants:
                    raise Problem(403, "task_authorization_changed")
                if name == "synthesize":
                    # Recheck under the same writer reservation used to publish
                    # the result. Never substitute freshly retrieved background
                    # for what the owner already stepped through.
                    report = outputs["inspect_evidence"]
                    if self.ws.assessment(project, plan["finding"]) != report:
                        raise Problem(409, "task_evidence_changed")
                    if "retrieve_references" in outputs and self.ws.references(
                            project, report, self.memory, self.knowledge) != outputs["retrieve_references"]:
                        raise Problem(409, "task_references_changed")
                    if time() >= row["expires"]:
                        raise Problem(409, "task_stopped")
                plan["output_bytes"] += size
                step.update(state="completed", finished=now())
                if name in ("inspect_evidence", "synthesize"):
                    step["snapshot"] = output["snapshot"]
                if name == "synthesize":
                    plan.update(state="completed", result=output)
                    outputs.clear()
                else:
                    plan["state"] = "ready"
                    outputs[name] = output
                    uncertain = approval and name == "inspect_evidence" and not self._certain(output)
                    if uncertain or json.loads(row["plan"]).get("pause_requested"):
                        plan.update(state="paused", generation=uid(),
                                    checkpoint_reason="owner_review_required" if uncertain else "owner_pause")
                self._save(db, plan, outputs)
            return plan
        except Exception as error:
            with self.ws.store.tx() as db:
                self._expire(db)
                row = self._row(db, project, ident)
                plan = json.loads(row["plan"])
                if row["owner"] == self.instance and plan["state"] == "running":
                    stop(plan, "failed", error.code if isinstance(error, Problem) else "task_capability_failed")
                    self._save(db, plan, {})
            if isinstance(error, Problem):
                raise
            raise Problem(503, "task_capability_failed") from error

    @staticmethod
    def _certain(report):
        return (report["status"] == "verified" and report["complete"]
                and not report["integrity_failures"] and bool(report["observations"]))

    def _execute(self, project, plan, name, inputs):
        if name == "inspect_evidence":
            return self.ws.assessment(project, plan["finding"])
        report = inputs["inspect_evidence"]
        if name not in {"retrieve_references", "synthesize"}:
            raise Problem(400, "unsupported_capability")
        if name == "retrieve_references":
            # Both manual and owner-approved automated retrieval must start
            # from current scoped evidence and its current review decision.
            if self.ws.assessment(project, plan["finding"]) != report:
                raise Problem(409, "task_evidence_changed")
            return self.ws.references(project, report, self.memory, self.knowledge)
        return dict(finding=report["finding"], hypothesis=report["hypothesis"], status=report["status"],
                    confidence=report["confidence"], observations=report["observations"],
                    integrity_failures=report["integrity_failures"], complete=report["complete"],
                    snapshot=report["snapshot"], review_digest=review_digest(report["review"]),
                    domain_guidance=report["guidance"],
                    review_guidance=SKILLS.resource(plan["skill"], limit=4096),
                    background=inputs.get("retrieve_references", {}))
