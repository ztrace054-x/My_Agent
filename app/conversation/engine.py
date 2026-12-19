"""Conversation orchestration. The review service has no dependency on this module."""
import threading
import json
from contextlib import closing, contextmanager
import os
from .task_planner import TaskPlanner
from .local_tasks import LocalTasks, LocalApprovals
from .memory import Memory
from .memory_capture import capture, memory_request
from .knowledge import Knowledge
from .evidence import INSUFFICIENT, knowledge_answer
from .defensive_intelligence import answer as defensive_answer
from .instructions import SKILLS
from .skills import GROUNDED_BUDGET
from .deep_research import Limits as ResearchLimits, run as deep_research
import logging
import sqlite3
from time import monotonic
from app.security.redaction import redact_evidence
from .providers import Control, LocalOnly, ProviderFailure, configuration_failure
from .operations import event
from .reasoning import (
    CLARIFY, CLARIFY_SKILL, ArtifactReview, RequestPlan, TurnPrompt, classify, command_text, is_research_request,
    is_skill_request, prepare, prompt_budget, skill_answer,
)
from .skill_execution import Journal
from .nexus_tools import mean_request, mean_scope, calculator_scope
from .calculator import compute, native_expression, roundtrip_expression
from .routing import TurnBudget, local_reply, prompt_size, requirements
from .store import Problem, uid
from .tool_policy import ToolPolicy
from .mcp_readonly import load_servers
from .public_intelligence import PublicIntelligence
from .context import context_budget

CHAT_FAILURE_MESSAGES = {
    "tool_approval_revoked": "The approval session ended. SORA stopped the tool workflow.",
    "invalid_tool_confirmation": "OpenAI did not confirm the exact local result.",
    "invalid_tool_call": "OpenAI returned an unverified calculator request. SORA did not execute it.",
    "provider_model_retired": "The configured OpenAI model has been retired. Select a supported model explicitly.",
    "provider_budget_exceeded": "The local context, output or spending budget blocked this request. Check the selected profile and turn cap.",
    "database_contention": "Local storage was busy. Check task history before resubmitting.",
    "paid_request_budget": "The selected provider's local paid request limit is exhausted.",
    "paid_budget_unavailable": "SORA could not reserve a paid request. No request was sent.",
    "provider_request_rejected": "The provider rejected this request. Check model availability, parameters and input limits.",
    "provider_declined": "The selected provider declined to complete the request.",
    "provider_unavailable": "The selected provider is temporarily unavailable.",
    "provider_unsupported_capability": "The selected provider does not support this input in SORA.",
    "provider_timeout": "The request timed out. This does not establish a quota issue; "
                        "the provider may have received the request.",
    "provider_rate_limit": "OpenAI reported rate limiting. Wait before manually resubmitting.",
    "provider_quota_exhausted": "OpenAI reported a credit or spend limit. Check the provider console before trying again.",
    "provider_quota": "The provider reported a rate or quota limit (HTTP 429). "
                      "Check its usage and rate limits before resubmitting.",
    "groq_quota_stop": "The local Groq stop marker blocks requests after a limit signal. "
                       "Review usage before clearing the marker.",
    "provider_quota_budget": "SORA stopped before sending because the recent quota estimate "
                             "did not cover this request.",
    "provider_auth": "The provider rejected authorization. Check the selected provider's "
                     "private configuration before trying again.",
    "provider_http_error": "The provider returned an HTTP error. Its cause is not known here; "
                           "check provider status and local diagnostics.",
    "provider_network": "Could not establish the provider connection. Check network and TLS settings.",
    "provider_not_configured": "The selected provider is not configured. Check Models.",
    "invalid_provider_configuration": "The selected provider configuration is invalid.",
    "provider_error": "The request failed without a confirmed cause. Check local diagnostics.",
    "incomplete_stream": "The provider stream ended before completion. Treat any partial reply as incomplete.",
    "incomplete_response": "The provider did not finish the reply. Treat any partial reply as incomplete.",
    "invalid_stream": "The provider sent an invalid stream. Treat any partial reply as incomplete.",
    "empty_response": "The provider finished without returning any text.",
}


class Engine:
    def __init__(self,store,router, *, max_workers=8, local_memory_capture=False):
        self.store,self.router=store,router
        self.max_workers = max_workers
        self.local_memory_capture = local_memory_capture
        self.mcp_servers = load_servers()
        self.mcp_enabled = os.getenv("SORA_MCP_ENABLED") == "yes"
        self.public_intelligence = PublicIntelligence.from_env()
        self.context_chars = context_budget()
        self.prompt_bytes = prompt_budget()
        self.research_limits = ResearchLimits.from_env()
        skill_state_dir = os.getenv("SORA_SKILL_STATE_DIR")
        self.skill_journal = Journal(skill_state_dir) if skill_state_dir else None
        self.memory = Memory(store.tx)
        self.knowledge = Knowledge(store.tx)
        self.planner = TaskPlanner(store, self.memory, self.knowledge)
        self.local_tasks = LocalTasks(store, self.memory, self.knowledge)
        self.local_approvals = LocalApprovals()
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

    def submit(self, cid, request, text, started=None, correlation=None, *, local_only=False, tool_session_allowed=None):
        started = monotonic() if started is None else started
        with self.lock:
            p = self.router.provider
            command = command_text(text)
            if local_only:
                if local_reply(command) is None:
                    raise Problem(409, "local_only_unsupported")
                p = LocalOnly()
            if mid := self.store.lookup(cid, request, text):
                if local_only and self.store.message(mid)['provider'] != LocalOnly.name:
                    raise Problem(409, 'request_locality_changed')
                return mid
            if self.local_memory_capture and memory_request(text) is not None:
                raise Problem(409, "memory_requires_local_route")
            if self.draining:
                raise Problem(503, "draining")
            if self.pending:
                raise Problem(503, "storage_recovery")
            roundtrip = roundtrip_expression(command)
            native = roundtrip if roundtrip is not None else native_expression(command)
            mean_roundtrip = mean_request(command, roundtrip=True)
            values = mean_request(command) if mean_roundtrip is None else mean_roundtrip
            continue_tool = roundtrip is not None or mean_roundtrip is not None
            if native is not None or values is not None:
                try:
                    if values is not None:
                        native = mean_scope(values)
                    else:
                        compute(native)
                        native = calculator_scope(native)
                except ValueError:
                    raise Problem(400, "invalid_calculator_expression") from None
                profile = self.router.model_profile(p)
                capability = "native_mean" if values is not None else "native_calculator"
                if (not getattr(p, capability, False) or not p.configured
                        or profile is None or "structured" not in profile.capabilities):
                    raise Problem(409, "openai_calculator_not_available")
                if continue_tool:
                    flag = "mean_roundtrip" if values is not None else "native_roundtrip"
                    if not getattr(p, flag, False) or profile.calls < 2:
                        raise Problem(409, "openai_roundtrip_not_available")
                if tool_session_allowed is None or not tool_session_allowed():
                    raise Problem(403, "tool_approval_revoked")
            parts = command.replace("\ufeff", " ").split(maxsplit=1)
            if parts and parts[0].lower().split(":", 1)[0] in {
                    "/local-search", "/local-compare", "/local-check", "/tools"}:
                raise Problem(409, "tool_requires_local_route")
            if not (is_skill_request(command) or local_reply(command) or command in {"/kb", "/research"}):
                if reason := configuration_failure(p):
                    raise Problem(503, reason)
            if len(self.active) >= self.max_workers:
                raise Problem(429, "capacity")
            mid, new = self.store.reserve(cid, request, text, p.name, p.model)
            if new:
                timeout = min(p.timeout, self.research_limits.seconds) if is_research_request(command) else p.timeout
                control = Control(timeout)
                control.reserve_paid = self.reserve_paid
                control.tool_scope = native
                control.native_roundtrip = continue_tool
                control.tool_session_allowed = tool_session_allowed
                def observe_attempt(attempt, index):
                    try:
                        self.store.begin_attempt(mid, attempt, index)
                    except sqlite3.Error:
                        event("usage_write_failed", "storage", level=logging.WARNING, turn_id=mid)

                control.on_attempt = observe_attempt
                worker = threading.Thread(target=self.run,
                    args=(cid, request, mid, p, control, started, correlation), daemon=True)
                self.active[mid] = (control, worker)
                try:
                    worker.start()
                except RuntimeError:
                    self.active.pop(mid)
                    self.persist(mid, "failed", "capacity", correlation, "")
                    raise Problem(503, "capacity") from None
        return mid

    @contextmanager
    def read_only_control(self, timeout, authorize):
        # Share the existing per-service worker budget and shutdown signals.
        with self.lock:
            if reason := self.readiness(inference=False):
                raise Problem(503, reason)
            if len(self.active) >= self.max_workers:
                raise Problem(429, "capacity")
            authorize()
            ident, control = uid(), Control(timeout)
            self.active[ident] = (control, threading.current_thread())
        try:
            yield control
        finally:
            with self.lock:
                self.active.pop(ident)

    def provider_status(self):
        # The caller holds the engine lock to pair the provider with its limits.
        result = self.router.status(include_options=True)
        caps = getattr(self.router.provider, "paid_caps", None)
        if caps is not None:
            try:
                result["paid_budget"] = self.store.paid_budget_status(result["provider"], caps)
            except sqlite3.Error:
                result["paid_budget"] = None
        return result

    def reserve_paid(self, provider, caps):
        try:
            return self.store.reserve_paid_request(provider, caps)
        except sqlite3.Error:
            raise ProviderFailure("paid_budget_unavailable") from None

    def review_image(self, image, approval, authorize, policy):
        # This path never assembles chat history, Memory, RAG, or workspace records.
        with self.lock:
            provider = self.router.provider
            if (approval["provider"], approval["model"]) != (provider.name, provider.model):
                raise Problem(409, "provider_changed")
            profile = self.router.vision_profile(provider)
            if not profile:
                raise Problem(409, "vision_unavailable")
            if self.router.availability(provider) != "configured_unprobed":
                raise Problem(503, "vision_unavailable")
            if reason := self.readiness(inference=False):
                raise Problem(503, reason)
            if len(self.active) >= self.max_workers:
                raise Problem(429, "capacity")
            control = Control(min(provider.timeout, 8))
            control.reserve_paid = self.reserve_paid
            control.category = "image review"
            control.prompt = TurnPrompt("image-review-v1", RequestPlan("direct", control.category),
                                        (), provider.image_messages(image, policy), "", "", ())
            size = provider.prompt_size(control.prompt)
            output_tokens = min(512, profile.output_tokens)
            if size > self.prompt_bytes or not TurnBudget(profile).allows(size, output_tokens):
                raise Problem(413, "provider_budget_exceeded")
            control.max_output_tokens = output_tokens
            control.budgeted = True
            authorize()
            ident = uid()
            self.active[ident] = (control, threading.current_thread())
        chunks, size = [], 0
        try:
            with closing(provider.stream([], control)) as stream:
                for delta in stream:
                    control.check()
                    size += len(delta.encode("utf-8"))
                    if size > 8000:
                        control.stop("output_limit")
                        raise ProviderFailure("output_limit")
                    chunks.append(delta)
            if reason := control.complete():
                raise ProviderFailure(reason)
            self.router.record(provider, True)
            return "".join(chunks)
        except (ProviderFailure, UnicodeError) as exc:
            code = str(exc)
            self.router.record(provider, False, code)
            if code in {"server_shutdown", "provider_timeout", "provider_auth", "provider_quota",
                        "paid_request_budget", "paid_budget_unavailable", "provider_unavailable"}:
                raise Problem(503, code) from None
            raise Problem(502, "visual_provider_failed") from None
        finally:
            with self.lock:
                self.active.pop(ident)

    def recommend_provider(self, query, context_bytes, output_tokens):
        command = command_text(query)
        plan = classify(command)
        calls = 2 if self.research_limits.steps > 1 else 1
        complexity, capabilities, calls = requirements(plan, command, calls)
        # Without a caller estimate this is only the request's byte floor.
        size = max(len(query.encode("utf-8")), context_bytes or 0) if calls else 0
        output = output_tokens if calls else 0
        result = self.router.recommend(complexity, capabilities, calls, size, output)
        return result | {"context_is_lower_bound": context_bytes is None and bool(calls)}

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
            mid, pending = item
            state, code, correlation, text = pending
            outcome = None
            try:
                if self.store.finish(mid, state, code, text=text):
                    outcome = ("terminal_write_recovered", code)
                else:
                    try:
                        current = self.store.message(mid)
                    except Problem as error:
                        if (error.status, error.code) == (404, "unknown_message"):
                            outcome = ("terminal_write_superseded", "message_removed")
                    else:
                        current_state = current["state"]
                        if current_state in {"completed", "partial", "failed", "interrupted", "cancelled"}:
                            # The database owns the terminal outcome; never replace it.
                            if (current_state, current["error"]) == (state, code):
                                outcome = ("terminal_write_recovered", code)
                            else:
                                outcome = ("terminal_write_superseded", "already_terminal")
            except sqlite3.Error:
                pass
            with self.lock:
                if self.pending.get(mid) is not pending:
                    return
                self.pending.pop(mid)
                if outcome is None:
                    # One attempt per tick, with no head-of-line blocking.
                    self.pending[mid] = pending
                    return
            event(outcome[0], "storage", turn_id=mid, request_id=correlation, reason=outcome[1])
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

    def run(self, cid, request, mid, p, control, started, correlation=None):
        if control.deadline is None:
            control.deadline = monotonic() + p.timeout
        timer = threading.Timer(control.remaining(), control.stop, args=("provider_timeout",))
        timer.daemon = True
        timer.start()
        state, code, provider_outcome = "completed", None, None
        terminal_text = ""
        research = False
        defensive_skill = None
        defensive_result = None
        ordinary_chat = False
        try:
            length=0
            overflow = []
            native = getattr(control, "tool_scope", None)
            calculation_instruction = ("Call calculate. After a tool result, reply with only its exact value."
                                       if getattr(control, "native_roundtrip", False) else "Calculate.")
            if native and native.definition.name == "mean":
                calculation_instruction = ("Call mean. After a tool result, reply with only its exact value."
                                           if control.native_roundtrip else "Call mean.")
            history = (self.store.context(cid, request, overflow=overflow) if native is None else
                       [{"role": "user", "text": calculation_instruction}])
            # Keep slash-command routing and prior-turn fences independent of
            # surrounding whitespace, without changing the stored transcript.
            for row in history:
                if row["role"] == "user":
                    row["text"] = command_text(row["text"])
            query = history[-1]["text"]
            if reply := local_reply(query):
                terminal_text = reply
                return
            if query == "/kb":
                terminal_text = "Use /kb followed by a question about your approved knowledge base."
                return
            plan = classify(query, prior=history[:-1])
            control.category = plan.category
            if native is not None:
                control.category = "openai mean" if native.definition.name == "mean" else "openai calculator"
            control.check()
            if native is None and self.local_memory_capture and not plan.isolated and plan.kind == "direct":
                try:
                    capture(self.memory, query)
                except sqlite3.Error:
                    event("memory_capture_unavailable", "storage", level=logging.WARNING, turn_id=mid)
            if plan.kind in {"clarify", "clarify-skill"}:
                terminal_text = CLARIFY if plan.kind == "clarify" else CLARIFY_SKILL
                return
            profile = self.router.model_profile(p)
            budget = TurnBudget(profile) if profile else None

            def stream(selected, control):
                control.check()
                if budget is not None:
                    if native is not None:
                        payload = p.prepare_payload(control.prompt.messages, control)
                        size = len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())
                    else:
                        size = getattr(p, "prompt_size", prompt_size)(control.prompt)
                    if not budget.allows(size, control.max_output_tokens):
                        raise ProviderFailure("provider_budget_exceeded")
                    if control.max_output_tokens is None:
                        control.max_output_tokens = budget.profile.output_tokens
                    budget.consume(size)
                    control.budgeted = True
                return p.stream(selected, control)

            artifact = None
            if plan.kind == "approved-skill":
                result = skill_answer(self.skill_journal, cid, query, control,
                                      model_review_available=configuration_failure(p) is None)
                if not isinstance(result, ArtifactReview):
                    terminal_text = result
                    return
                artifact = result.evidence
                plan = RequestPlan("defensive-advisory", "security analysis", skill=result.skill)
                history = [{"role": "user", "text": result.question}]
            if plan.kind == "deep-research":
                research = True
                def progress(stage, message):
                    control.check()
                    if not self.store.research_progress(mid, stage, f"- {message}\n\n"):
                        raise ProviderFailure("provider_error")
                    event("research_progress", "engine", turn_id=mid,
                          request_id=correlation, stage=stage)
                terminal_text = deep_research(
                    p, control, self.knowledge, plan, query[len("/research"):],
                    self.research_limits, prompt_budget=self.prompt_bytes,
                    knowledge_limit=self.knowledge_limit, progress=progress, stream_model=stream,
                    planning_allowed=profile is None or profile.calls >= 2)
                provider_outcome = True if control.attempts else None
                return
            if plan.kind == "defensive-advisory":
                defensive_skill = f"{plan.skill}@{SKILLS.entries[plan.skill]['version']}"
                event("defensive_skill_selected", "engine", turn_id=mid, request_id=correlation,
                      stage=defensive_skill)
            if native is not None:
                control.max_output_tokens = min(256, profile.output_tokens) if profile else 256
                # Do not assemble prior turns, Memory, RAG, or unrelated instructions.
                # The owner's expression appears once, in the closed enum on the wire.
                prompt = TurnPrompt("native-calculator-v1", plan, tuple(history),
                                    ({"role": "user", "content": history[0]["text"]},), "", "", ())
            else:
                prompt = prepare(history, plan, self.memory, self.knowledge,
                                 history_chars=self.context_chars, budget=self.prompt_bytes,
                                 memory_limit=self.memory_limit, memory_budget=self.memory_budget,
                                 knowledge_limit=self.knowledge_limit, artifact=artifact, overflow=overflow)
            if prompt is None:
                terminal_text = CLARIFY
                return
            control.prompt = prompt
            control.memory, control.knowledge = prompt.memory, prompt.knowledge
            control.skill_references = prompt.references
            selected = list(prompt.history)
            if plan.kind in {"knowledge", "defensive-advisory"}:
                control.check()
                if defensive_skill:
                    control.max_output_tokens = GROUNDED_BUDGET["output_tokens"]
                if control.knowledge == "[]":
                    answer = INSUFFICIENT
                else:
                    # Keep the evidence query isolated from prior chat and private memory.
                    raw = []
                    for text in stream(selected[-1:], control):
                        control.check()
                        length += len(text.encode()) if defensive_skill else len(text)
                        if length > (GROUNDED_BUDGET["output_bytes"] if defensive_skill else 64000):
                            raise ProviderFailure("output_limit")
                        raw.append(text)
                    validator = defensive_answer if defensive_skill else knowledge_answer
                    answer = validator("".join(raw), control.knowledge)
                control.check()
                terminal_text = answer
                if defensive_skill:
                    defensive_result = "insufficient_evidence" if answer == INSUFFICIENT else "verified_excerpts"
                provider_outcome = True if control.knowledge != "[]" else None
                return
            report_chunks = [] if any(
                reference.startswith("---\nname: evidence-report\n")
                for reference in control.skill_references
            ) else None
            ordinary_chat = report_chunks is None
            for text in stream(selected, control):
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
            if getattr(control, "native_roundtrip", False):
                try:
                    confirmation = "".join(stream(selected, control))
                except ProviderFailure as exc:
                    # The first stream already persisted a verified local answer.
                    # Only a pre-dispatch denial of its confirmation is partial.
                    if (str(exc) in {"paid_request_budget", "provider_budget_exceeded"}
                            and getattr(control, "tool_receipt", None) is not None
                            and len(control.attempts) == 1 and control.attempts[0].success):
                        state, code = "partial", str(exc)
                        return
                    raise
                control.check()
                if confirmation.strip() != control.tool_value:
                    raise ProviderFailure("invalid_tool_confirmation")
                terminal_text = "\n\nOpenAI confirmed the local result on its second response."
            if report_chunks is not None:
                # Match across provider chunks and publish only after successful completion.
                answer = redact_evidence("".join(report_chunks))
                if not answer:
                    raise ProviderFailure("empty_response")
                terminal_text = answer
            provider_outcome = True
        except Exception as exc:
            allowed = set(CHAT_FAILURE_MESSAGES) | {"provider_network","provider_budget_exceeded","provider_quota","provider_quota_budget","confirm_free_plan","groq_quota_stop","provider_timeout","provider_auth","provider_http_error","incomplete_response","invalid_stream","incomplete_stream","empty_response","output_limit","provider_dns_capacity","research_quota","research_input_limit","provider_not_configured","invalid_provider_configuration"}
            if isinstance(exc, sqlite3.Error):
                busy = (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                code = "database_contention" if busy else "storage_error"
            else:
                code = str(exc) if isinstance(exc, ProviderFailure) and str(exc) in allowed else "provider_error"
                provider_outcome = None if code in {"provider_budget_exceeded", "provider_quota_budget"} else False
            state = "interrupted" if code in ("incomplete_stream", "incomplete_response") else "failed"
        finally:
            reason = control.complete()
            if reason:
                code = reason
                state = {"server_shutdown": "interrupted", "cancelled": "cancelled"}.get(reason, "failed")
                provider_outcome = False if reason == "provider_timeout" else None
            if state != "completed":
                terminal_text = ""
                if research and state != "cancelled" and code != "server_shutdown":
                    terminal_text = {
                        "provider_budget_exceeded": "Research stopped before sending a request that exceeded the local model budget.",
                        "provider_quota_budget": "Research stopped before sending a request that exceeded the recent quota estimate.",
                        "research_quota": "Research stopped: the provider rate or quota limit was reached. Try again later.",
                        "provider_timeout": "Research stopped: the time limit was reached.",
                        "provider_not_configured": "Research stopped: the starting provider is no longer configured.",
                        "invalid_provider_configuration": "Research stopped: the starting provider configuration is invalid.",
                        "research_input_limit": "Research stopped: the input budget was reached. Try a shorter question.",
                        "output_limit": "Research stopped: the provider output exceeded its limit.",
                    }.get(code, "Research did not finish. No unverified answer was published.")
                elif ordinary_chat and (guidance := CHAT_FAILURE_MESSAGES.get(code)):
                    note = ("\n\n" if length else "") + guidance + " No automatic retry was made."
                    if length + len(note) <= 64000:
                        terminal_text = note
            elapsed_ms = (monotonic() - started) * 1000
            timer.cancel()
            timer.join()
            try:
                if provider_outcome is not None:
                    self.router.record(p, provider_outcome, code)
                if self.persist(mid, state, code, correlation, terminal_text):
                    event("turn_finished", "engine", turn_id=mid, request_id=correlation,
                          reason=code or state, duration_ms=round(elapsed_ms, 1),
                          stage=getattr(control, "failure_stage", None))
                if defensive_skill:
                    event("defensive_skill_finished", "engine", turn_id=mid, request_id=correlation,
                          stage=defensive_skill, status=state, reason=code or defensive_result)
                self.store.record_usage(mid, control.attempts, elapsed_ms)
            except sqlite3.Error:
                event("usage_write_failed", "storage", level=logging.WARNING, turn_id=mid)
            finally:
                with self.lock:
                    self.active.pop(mid, None)
