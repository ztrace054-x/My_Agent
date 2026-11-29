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
    def __init__(self,store,router):
        self.store,self.router=store,router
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
        self.lock=threading.Lock()
        self.active={}

    def submit(self,cid,request,text,started=None):
        started = monotonic() if started is None else started
        p=self.router.provider
        if getattr(p,"configuration_error",False):
            raise Problem(503,"invalid_provider_configuration")
        if not p.configured:
            raise Problem(503,"provider_not_configured")
        with self.lock:
            if len(self.active)>=8:
                raise Problem(429,"capacity")
            mid,new=self.store.reserve(cid,request,text,p.name,p.model)
            if new:
                control=Control()
                def observe_attempt(attempt, index):
                    try:
                        self.store.begin_attempt(mid, attempt, index)
                    except sqlite3.Error:
                        logging.getLogger(__name__).warning("Usage storage unavailable")

                control.on_attempt = observe_attempt
                self.active[mid]=control
                try:
                    threading.Thread(target=self.run,args=(cid,request,mid,control,started),daemon=True).start()
                except RuntimeError:
                    self.active.pop(mid)
                    self.store.finish(mid,"failed","capacity")
                    raise Problem(503,"capacity") from None
        return mid

    def cancel(self,mid):
        self.store.message(mid)
        with self.lock:
            control=self.active.get(mid)
            if control:
                control.stop("cancelled")
                self.store.finish(mid,"cancelled","cancelled")
        return self.store.message(mid)["state"]

    def shutdown(self):
        with self.lock:
            for mid,control in self.active.items():
                control.stop("server_shutdown")
                self.store.finish(mid, "interrupted", "server_shutdown")

    def run(self,cid,request,mid,control,started):
        p=self.router.provider
        def expire():
            control.stop("provider_timeout")
            if self.store.finish(mid, "failed", "provider_timeout"):
                self.router.record(False)

        timer = threading.Timer(p.timeout, expire)
        timer.daemon=True
        timer.start()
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
                if self.store.append(mid, answer) and self.store.finish(mid, "completed") and control.knowledge != "[]":
                    self.router.record(True)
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
                if not self.store.append(mid, answer):
                    return
            if self.store.finish(mid,"completed"):
                self.router.record(True)
        except Exception as exc:
            allowed={"confirm_free_plan","groq_quota_stop","provider_timeout","provider_auth","provider_http_error","incomplete_response","invalid_stream","incomplete_stream","empty_response","output_limit"}
            code=control.reason or (str(exc) if isinstance(exc,ProviderFailure) and str(exc) in allowed else "provider_error")
            state = {"server_shutdown": "interrupted", "cancelled": "cancelled", "incomplete_stream": "interrupted",
                     "incomplete_response": "interrupted"}.get(code, "failed")
            self.store.finish(mid, state, code)
            if code!="cancelled":
                self.router.record(False)
        finally:
            elapsed_ms = (monotonic() - started) * 1000
            timer.cancel()
            try:
                self.store.record_usage(mid, control.attempts, elapsed_ms)
            except sqlite3.Error:
                logging.getLogger(__name__).warning("Usage storage unavailable")
            with self.lock:
                self.active.pop(mid,None)
