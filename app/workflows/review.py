"""Local scope check, human decision and defensive report drafting."""
from datetime import UTC, datetime
from threading import Lock

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context

from app.core.models import Approval, ReviewInput, ReviewState
from app.modules.evidence import normalize
from app.modules.report import render_draft
from app.providers import Assessment, AssessmentProvider
from app.security.audit import ApprovalAudit, canonical, digest
from app.security.redaction import redact_evidence
from app.security.scope_policy import (
    ScopeDecisionEngine,
    ScopePolicyLoader,
    ScopeRequest,
)


class LocalReview:
    """Expose start and approval only, keeping graph mutations private."""

    def __init__(self, graph, scope: ScopeDecisionEngine, *, structured: bool):
        self._graph = graph
        self._scope = scope
        self._structured = structured
        self._lock = Lock()

    def invoke(self, submission, *, config: dict) -> dict:
        thread = config["configurable"]["thread_id"]
        if not isinstance(thread, str) or not thread:
            raise ValueError("Expected a nonempty review thread ID")
        config = {"configurable": {"thread_id": thread}}
        with self._lock, tracing_context(enabled=False):
            snapshot = self._graph.get_state(config)
            if isinstance(submission, Command):
                if submission.update is not None or submission.goto or submission.graph is not None:
                    return {"status": "invalid_transition"}
                if snapshot.next != ("human_review",) or not any(
                    task.interrupts for task in snapshot.tasks
                ):
                    return {"status": "invalid_transition"}
                decision = submission.resume
                if not isinstance(decision, dict) or type(decision.get("accepted")) is not bool:
                    decision = {"accepted": None}
                else:
                    reviewer = decision.get("reviewer")
                    decision = {
                        "accepted": decision["accepted"],
                        "reviewer": redact_evidence(reviewer).strip()
                        if isinstance(reviewer, str) and reviewer.isprintable() else "",
                    }
                return self._graph.invoke(Command(resume=decision), config=config)
            if snapshot.created_at is not None:
                return {"status": "invalid_transition"}
            field = "evidence" if self._structured else "observation"
            if not isinstance(submission, dict) or submission.keys() != {"asset_id", field}:
                return {"status": "invalid_submission"}
            asset = submission["asset_id"]
            decision = self._scope.decide(ScopeRequest(asset_id=asset))
            if not decision.allowed:
                return {"status": "out_of_scope", "scope_decision": decision.model_dump()}
            if self._structured:
                try:
                    evidence = normalize(submission["evidence"])
                except ValueError:
                    return {"status": "invalid_evidence", "scope_decision": decision.model_dump()}
                return self._graph.invoke(
                    {"asset_id": asset, "observation": evidence["observation"], "evidence": evidence},
                    config=config,
                )
            observation = submission["observation"]
            if not isinstance(observation, str):
                return {"status": "invalid_observation", "scope_decision": decision.model_dump()}
            return self._graph.invoke(
                {"asset_id": asset, "observation": redact_evidence(observation)}, config=config
            )


def build_review_graph(scope_config: object, *, audit: ApprovalAudit | None = None,
                       provider: AssessmentProvider | None = None):
    policy = ScopePolicyLoader.validate(scope_config)
    if provider is not None:
        for assets in (policy.allowed_assets, policy.excluded_assets):
            if len(set(assets)) != len(assets):
                raise ValueError("Duplicate scope asset")
        if audit is None:
            raise ValueError("Structured review requires an audit")
    scope = ScopeDecisionEngine(policy)
    policy_digest = digest(canonical(policy.model_dump(mode="json")))

    def check_scope(state: ReviewState) -> dict:
        decision = scope.decide(ScopeRequest(asset_id=state["asset_id"]))
        if not decision.allowed:
            return {"status": "out_of_scope", "scope_decision": decision.model_dump()}
        observation = state["observation"]
        if not isinstance(observation, str) or not observation.strip():
            return {"status": "invalid_observation", "scope_decision": decision.model_dump()}
        return {"status": "awaiting_review", "scope_decision": decision.model_dump()}

    def assess_evidence(state: ReviewState) -> dict:
        try:
            if provider is None:
                return {"status": "provider_failure"}
            assessment = Assessment.model_validate(provider.assess(state["evidence"].copy()))
        except TimeoutError:
            return {"status": "provider_timeout"}
        except Exception:  # noqa: BLE001 - provider exceptions must never expose evidence.
            return {"status": "provider_failure"}
        evidence = state["evidence"]
        return {"observation": (
            "Offline inventory assessment (unverified)\n"
            f"Title: {redact_evidence(assessment.title)}\n"
            f"Severity: {assessment.severity}\n"
            f"Confidence: {assessment.confidence}\n"
            f"Possible impact: {redact_evidence(assessment.impact)}\n"
            f"Suggested remediation: {redact_evidence(assessment.remediation)}\n"
            f"Evidence source: {evidence['source']}\n"
            f"Processed at (UTC): {evidence['processed_at']}\n"
            f"Declared owner status: {evidence['owner_status']}\n"
            f"Operator observation: {evidence['observation']}"
        )}

    def human_review(state: ReviewState, config: RunnableConfig) -> dict:
        decision = interrupt({
            "asset_id": state["asset_id"],
            "observation": state["observation"],
            "scope_decision": state["scope_decision"],
        })
        if not isinstance(decision, dict) or type(decision.get("accepted")) is not bool:
            return {"status": "invalid_approval"}
        reviewer = decision.get("reviewer")
        if not isinstance(reviewer, str) or not reviewer.strip() or not reviewer.isprintable():
            return {"status": "invalid_approval"}
        approval: Approval = {
            "accepted": decision["accepted"],
            "reviewer": reviewer.strip(),
            "recorded_at": datetime.now(UTC).isoformat(),
        }
        if audit is not None:
            audit.record(config["configurable"]["thread_id"], {
                "asset_id": state["asset_id"],
                "evidence_sha256": digest(state["observation"]),
                "policy_sha256": policy_digest,
                "scope_decision": state["scope_decision"],
                "identity_kind": "self_reported",
                **approval,
            })
        return {"approval": approval, "status": "approved" if approval["accepted"] else "declined"}

    def draft_report(state: ReviewState) -> dict:
        return {
            "status": "drafted",
            "draft": render_draft(state["asset_id"], state["observation"], state["approval"]),
        }

    graph = StateGraph(ReviewState, input_schema=ReviewInput)
    graph.add_node("check_scope", check_scope)
    after_scope = "human_review"
    if provider is not None:
        after_scope = "assess_evidence"
        graph.add_node(after_scope, assess_evidence)
        graph.add_conditional_edges(
            after_scope, lambda state: state["status"] == "awaiting_review",
            {True: "human_review", False: END},
        )
    graph.add_node("human_review", human_review)
    graph.add_node("draft_report", draft_report)
    graph.add_edge(START, "check_scope")
    graph.add_conditional_edges(
        "check_scope", lambda state: state["status"] == "awaiting_review",
        {True: after_scope, False: END},
    )
    graph.add_conditional_edges(
        "human_review", lambda state: state["status"] == "approved",
        {True: "draft_report", False: END},
    )
    graph.add_edge("draft_report", END)
    return LocalReview(graph.compile(checkpointer=InMemorySaver()), scope, structured=provider is not None)
