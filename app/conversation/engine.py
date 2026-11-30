"""Conversation orchestration. The review service has no dependency on this module."""
import threading
import os
from .memory import Memory
from .knowledge import Knowledge
from .evidence import INSUFFICIENT, evidence_answer
import logging
import sqlite3
from time import monotonic
from dataclasses import dataclass
from typing import Protocol
from app.security.redaction import redact_evidence
from .instructions import skill_references
from .providers import Control, ProviderFailure
from .operations import event
from .store import Problem
from .context import context_budget, plan_task, select_history

@dataclass(frozen=True)
class ExecutionResult:
    allowed: bool
    reason: str

class OwnerAuthorization(Protocol):
    def permits(self, owner_id: str, tool: str, operation_id: str) -> bool: ...

class ToolPolicy:
    registry: tuple[str,...] = ()
    def authorize(self, tool, owner_id, operation_id, authority: OwnerAuthorization):
        if tool not in self.registry:
            return ExecutionResult(False,"unregistered_tool")
        return ExecutionResult(authority.permits(owner_id,tool,operation_id),"owner_decision")

class Engine:
    def __init__(self,store,router, *, max_workers=8):
        self.store,self.router=store,router
        self.max_workers = max_workers
        self.context_chars = context_budget()
        self.memory = Memory(store.tx)
        self.knowledge = Knowledge(store.tx)
        self.knowledge_limit = int(os.getenv("SORA_KNOWLEDGE_LIMIT", "4"))
        if not 1 <= self.knowledge_limit <= 20:
            raise ValueError("Invalid knowledge retrieval limit")
        self.memory_limit = int(os.getenv("SORA_MEMORY_LIMIT","3"))
        self.memory_budget = int(os.getenv("SORA_MEMORY_CHARS","1200"))
        if not 0 <= self.memory_limit <= 30 or not 0 <= self.memory_budget <= 8000:
            raise ValueError("Invalid memory retrieval limits")
        self.lock=threading.RLock()
        self.active = {}
        self.pending = {}
        self.draining = False
        self.recovery_lock = threading.Lock()

    def submit(self, cid, request, text, started=None, correlation=None):
        started = monotonic() if started is None else started
        p = self.router.provider
        with self.lock:
            if mid := self.store.lookup(cid, request, text):
                return mid
            if self.draining:
                raise Problem(503, "draining")
            if self.pending:
                raise Problem(503, "storage_recovery")
            if getattr(p, "configuration_error", False):
                raise Problem(503, "invalid_provider_configuration")
            if not p.configured:
                raise Problem(503, "provider_not_configured")
            if len(self.active) >= self.max_workers:
                raise Problem(429, "capacity")
            mid, new = self.store.reserve(cid, request, text, p.name, p.model)
            if new:
                control = Control(p.timeout)
                def observe_attempt(attempt, index):
                    try:
                        self.store.begin_attempt(mid, attempt, index)
                    except sqlite3.Error:
                        event("usage_write_failed", "storage", level=logging.WARNING, turn_id=mid)

                control.on_attempt = observe_attempt
                worker = threading.Thread(target=self.run,
                    args=(cid, request, mid, control, started, correlation), daemon=True)
                self.active[mid] = (control, worker)
                try:
                    worker.start()
                except RuntimeError:
                    self.active.pop(mid)
                    self.persist(mid, "failed", "capacity", correlation, "")
                    raise Problem(503, "capacity") from None
        return mid

    def persist(self, mid, state, code, correlation, text):
        try:
            return self.store.finish(mid, state, code, text=text)
        except sqlite3.Error:
            # Assign before the active worker is removed. Readiness and admission
            # remain degraded until the terminal transaction can be verified.
            with self.lock:
                self.pending[mid] = (state, code, correlation, text)
            event("terminal_write_failed", "storage", level=logging.ERROR,
                  turn_id=mid, request_id=correlation, reason="sqlite_error")
            return False

    def recover(self):
        if not self.recovery_lock.acquire(blocking=False):
            return
        try:
            with self.lock:
                item = next(iter(self.pending.items()), None)
            if item is None:
                return
            mid, (state, code, correlation, text) = item
            try:
                if not self.store.finish(mid, state, code, text=text):
                    row = self.store.message(mid)
                    if (row["state"], row["error"]) != (state, code):
                        return
            except (sqlite3.Error, Problem):
                return
            with self.lock:
                self.pending.pop(mid, None)
            event("terminal_write_recovered", "storage", turn_id=mid,
                  request_id=correlation, reason=code)
        finally:
            self.recovery_lock.release()

    def readiness(self, *, inference=True):
        with self.lock:
            if self.draining:
                return "draining"
            if self.pending:
                return "storage_recovery"
        if inference and not self.router.provider.configured:
            return "provider_unavailable"
        return None

    def cancel(self, mid):
        self.store.message(mid)
        with self.lock:
            entry = self.active.get(mid)
        if entry:
            control, _ = entry
            control.stop("cancelled")
            entry[1].join(.35)
        result = self.store.message(mid)["state"]
        if result == "streaming" and self.readiness(inference=False) == "storage_recovery":
            raise Problem(503, "storage_recovery")
        return result

    def begin_shutdown(self):
        with self.lock:
            self.draining = True
            active = list(self.active.values())
        for control, _ in active:
            control.stop("server_shutdown")
        return active

    def shutdown(self, timeout=3):
        deadline = monotonic() + timeout
        for _, worker in self.begin_shutdown():
            worker.join(max(0, deadline - monotonic()))
        with self.lock:
            return not self.active

    def run(self, cid, request, mid, control, started, correlation=None):
        p = self.router.provider
        if control.deadline is None:
            control.deadline = monotonic() + p.timeout
        timer = threading.Timer(control.remaining(), control.stop, args=("provider_timeout",))
        timer.daemon = True
        timer.start()
        state, code, provider_outcome = "completed", None, None
        terminal_text = ""
        try:
            length=0
            history = self.store.context(cid,request)
            control.category = plan_task(history[-1]["text"]).category if history else "conversation"
            if history and not history[-1]["text"].startswith("/kb") and self.memory_limit and self.memory_budget:
                control.memory = self.memory.context(history[-1]["text"],history,self.memory_limit,self.memory_budget)
            query = history[-1]["text"] if history else ""
            knowledge_turn = query == "/kb" or query.startswith("/kb ")
            if knowledge_turn:
                control.memory = ""
                control.knowledge = self.knowledge.context(query[4:], self.knowledge_limit)
            selected = select_history(history, self.context_chars)
            if knowledge_turn:
                control.check()
                if control.knowledge == "[]":
                    answer = INSUFFICIENT
                else:
                    # Keep the evidence query isolated from prior chat and private memory.
                    raw = []
                    for text in p.stream(selected[-1:], control):
                        control.check()
                        length += len(text)
                        if length > 64000:
                            raise ProviderFailure("output_limit")
                        raw.append(text)
                    answer = evidence_answer("".join(raw), control.knowledge)
                control.check()
                terminal_text = answer
                provider_outcome = True if control.knowledge != "[]" else None
                return
            control.skill_references = skill_references(selected)
            report_chunks = [] if any(
                reference.startswith("---\nname: evidence-report\n")
                for reference in control.skill_references
            ) else None
            for text in p.stream(selected,control):
                control.check()
                length+=len(text)
                if length>64000:
                    raise ProviderFailure("output_limit")
                if report_chunks is not None:
                    report_chunks.append(text)
                elif not self.store.append(mid,text):
                    return
            control.check()
            if not length:
                raise ProviderFailure("empty_response")
            if report_chunks is not None:
                # Match across provider chunks and publish only after successful completion.
                answer = redact_evidence("".join(report_chunks))
                if not answer:
                    raise ProviderFailure("empty_response")
                terminal_text = answer
            provider_outcome = True
        except Exception as exc:
            allowed={"confirm_free_plan","groq_quota_stop","provider_timeout","provider_auth","provider_http_error","incomplete_response","invalid_stream","incomplete_stream","empty_response","output_limit","provider_dns_capacity"}
            if isinstance(exc, sqlite3.Error):
                code = "storage_error"
            else:
                code = str(exc) if isinstance(exc, ProviderFailure) and str(exc) in allowed else "provider_error"
                provider_outcome = False
            state = "interrupted" if code in ("incomplete_stream", "incomplete_response") else "failed"
        finally:
            reason = control.complete()
            if reason:
                code = reason
                state = {"server_shutdown": "interrupted", "cancelled": "cancelled"}.get(reason, "failed")
                provider_outcome = False if reason == "provider_timeout" else None
            elapsed_ms = (monotonic() - started) * 1000
            timer.cancel()
            timer.join()
            try:
                if provider_outcome is not None:
                    self.router.record(provider_outcome)
                if self.persist(mid, state, code, correlation, terminal_text if state == "completed" else ""):
                    event("turn_finished", "engine", turn_id=mid, request_id=correlation,
                          reason=code or state, duration_ms=round(elapsed_ms, 1),
                          stage=getattr(control, "failure_stage", None))
                self.store.record_usage(mid, control.attempts, elapsed_ms)
            except sqlite3.Error:
                event("usage_write_failed", "storage", level=logging.WARNING, turn_id=mid)
            finally:
                with self.lock:
                    self.active.pop(mid, None)
