"""Owner-stepped, process-local orchestration of bounded finding review tasks."""
from copy import deepcopy
from threading import Lock
from time import monotonic

from .instructions import SKILLS
from .retrieval import json_bytes
from .security_workspaces import Workspaces, fields
from .store import Problem, uid

GOALS = {"review_evidence": "evidence-assessment", "research_remediation": "remediation-guidance"}
TTL = 600
MAX_TASKS = 32
MAX_BYTES = 32768


class TaskPlanner:
    def __init__(self, store, memory, knowledge):
        self.ws = Workspaces(store)
        self.memory = memory
        self.knowledge = knowledge
        self.tasks = {}
        self.running = 0
        self.lock = Lock()

    def _authority(self, project, target):
        with self.ws.store.tx(write=False) as db:
            grants = []
            for op in ("assessment_plan", "evidence_review"):
                scope = self.ws._scope(db, project, target, op)
                if not scope["allowed"]:
                    raise Problem(403, scope["reason"])
                grants.append(scope["authorization"])
            return grants

    def create(self, project, body):
        data = fields(body, {"finding": 36, "goal": 32})
        skill = GOALS.get(data["goal"])
        if not skill:
            raise Problem(400, "unsupported_task_goal")
        with self.ws.store.tx(write=False) as db:
            target = self.ws._record(db, project, data["finding"], "finding")["parent"]
        grants = self._authority(project, target)
        capabilities = ["inspect_evidence"]
        if data["goal"] == "research_remediation":
            capabilities.append("retrieve_references")
        capabilities.append("synthesize")
        steps = [dict(capability=name, depends_on=capabilities[:i], state="pending")
                 for i, name in enumerate(capabilities)]
        plan = dict(id=uid(), project=project, target=target, **data, skill=skill, steps=steps,
                    state="awaiting_approval", result=None)
        with self.lock:
            self._expire()
            if len(self.tasks) >= MAX_TASKS:
                raise Problem(429, "task_capacity")
            self.tasks[plan["id"]] = (plan, monotonic() + TTL, grants, {})
            return deepcopy(plan)

    def _expire(self):
        for key, (_, deadline, _, _) in list(self.tasks.items()):
            if monotonic() >= deadline:
                del self.tasks[key]

    def action(self, project, ident, action, body):
        with self.lock:
            self._expire()
            entry = self.tasks.get(ident)
            if not entry or entry[0]["project"] != project:
                raise Problem(404, "not_found")
            plan, deadline, grants, outputs = entry
            if action == "cancel" and body == {}:
                if plan["state"] not in ("completed", "failed"):
                    plan["state"] = "cancelled"
                    for step in plan["steps"]:
                        if step["state"] in ("pending", "running"):
                            step["state"] = "cancelled"
                    outputs.clear()
                return {"id": ident, "state": plan["state"]}
            if self._authority(project, plan["target"]) != grants:
                raise Problem(403, "task_authorization_changed")
            if action == "status":
                return deepcopy(plan)
            if action == "approve" and isinstance(body, dict) and set(body) == {"approve"} and body["approve"] is True:
                if plan["state"] != "awaiting_approval":
                    raise Problem(409, "task_state_conflict")
                plan["state"] = "ready"
                return deepcopy(plan)
            if action != "advance" or type(body) is not dict or set(body) != {"step"}:
                raise Problem(400, "invalid_task_action")
            step = next((s for s in plan["steps"] if s["state"] == "pending"), None)
            if plan["state"] != "ready" or not step or body["step"] != step["capability"]:
                raise Problem(409, "task_state_conflict")
            if self.running >= 4:
                raise Problem(429, "task_worker_capacity")
            self.running += 1
            plan["state"], step["state"] = "running", "running"
            inputs = outputs.copy()

        try:
            output = self._execute(project, plan, step["capability"], inputs)
            if json_bytes(output) > MAX_BYTES:
                raise Problem(413, "task_output_budget")
            with self.lock:
                if monotonic() >= deadline or plan["state"] == "cancelled":
                    raise Problem(409, "task_stopped")
                if self._authority(project, plan["target"]) != grants:
                    raise Problem(403, "task_authorization_changed")
                step["state"] = "completed"
                if step["capability"] == "synthesize":
                    plan["state"], plan["result"] = "completed", output
                    outputs.clear()
                else:
                    outputs[step["capability"]] = output
                    plan["state"] = "ready"
                return deepcopy(plan)
        except Exception as error:
            with self.lock:
                if plan["state"] != "cancelled":
                    plan["state"], step["state"] = "failed", "failed"
                    plan["error"] = error.code if isinstance(error, Problem) else "task_capability_failed"
                    for remaining in plan["steps"]:
                        if remaining["state"] == "pending":
                            remaining["state"] = "skipped"
                    outputs.clear()
            if isinstance(error, Problem):
                raise
            raise Problem(503, "task_capability_failed") from error
        finally:
            with self.lock:
                self.running -= 1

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
