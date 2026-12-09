"""Owner-stepped local plans with transactional reservations and durable checkpoints."""
import json
from threading import BoundedSemaphore
from time import time

from .instructions import SKILLS
from .retrieval import json_bytes
from .security_workspaces import Workspaces, fields
from .store import Problem, uid

GOALS = {"review_evidence": "evidence-assessment", "research_remediation": "remediation-guidance"}
TTL = 600
MAX_TASKS = 32
MAX_BYTES = 32768
TERMINAL = {"completed", "cancelled", "failed", "expired"}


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

    @staticmethod
    def _row(db, project, ident):
        row = db.execute("SELECT * FROM agent_tasks WHERE project=? AND id=?", (project, ident)).fetchone()
        if row is None:
            raise Problem(404, "not_found")
        return row

    def action(self, project, ident, action, body):
        if action != "advance":
            return self._action(project, ident, action, body)
        if not self.workers.acquire(blocking=False):
            raise Problem(429, "task_worker_capacity")
        try:
            return self._action(project, ident, action, body)
        finally:
            self.workers.release()

    def _action(self, project, ident, action, body):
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
            if action in ("approve", "resume"):
                if type(body) is not dict or body.get("approve") is not True:
                    raise Problem(400, "invalid_task_action")
                expected = "awaiting_approval" if action == "approve" else "interrupted"
                if plan["state"] != expected or body != {"approve": True, **generation}:
                    raise Problem(409, "task_state_conflict")
                plan["state"] = "ready"
                self._save(db, plan, outputs)
                return plan
            if action != "advance" or type(body) is not dict or "step" not in body:
                raise Problem(400, "invalid_task_action")
            step = next((s for s in plan["steps"] if s["state"] == "pending"), None)
            if (plan["state"] != "ready" or not step or body != {"step": step["capability"], **generation}
                    or any(dep not in outputs for dep in step["depends_on"])
                    or plan["attempts"] >= plan["step_budget"]):
                raise Problem(409, "task_state_conflict")
            name = step["capability"]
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
                plan["output_bytes"] += size
                step["state"] = "completed"
                if name == "synthesize":
                    plan.update(state="completed", result=output)
                    outputs.clear()
                else:
                    plan["state"] = "ready"
                    outputs[name] = output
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

    def _execute(self, project, plan, name, inputs):
        if name == "inspect_evidence":
            return self.ws.assessment(project, plan["finding"])
        report = inputs["inspect_evidence"]
        if name == "retrieve_references":
            return self.ws.references(project, report, self.memory, self.knowledge)
        if name != "synthesize":
            raise Problem(400, "unsupported_capability")
        current = self.ws.assessment(project, plan["finding"])
        if current != report:
            raise Problem(409, "task_evidence_changed")
        return dict(finding=report["finding"], hypothesis=report["hypothesis"], status=report["status"],
                    confidence=report["confidence"], observations=report["observations"],
                    integrity_failures=report["integrity_failures"], complete=report["complete"],
                    snapshot=report["snapshot"], domain_guidance=report["guidance"],
                    review_guidance=SKILLS.resource(plan["skill"], limit=4096),
                    background=inputs.get("retrieve_references", {}))
