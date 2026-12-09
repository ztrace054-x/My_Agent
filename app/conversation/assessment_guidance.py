"""Advisory assessment progress over stored evidence, never target activity."""
from collections import Counter

from .reasoning import DEFENSIVE_REVIEW_SKILLS, classify

FINDING_LIMIT = 12
NEXT_STEPS = {
    "integrity_failure": "Review the recorded source and replace invalid evidence with a redacted, approved copy.",
    "evidence_window_limited": "Review the full finding record before drawing a conclusion.",
    "finding_window_limited": "Continue with the remaining registered findings before reporting overall progress.",
    "missing_evidence": "Look for already available, approved artifacts that support or contradict the finding.",
    "stale_decision": "Review the current evidence snapshot before relying on the earlier decision.",
    "plan_not_current": "Review the local assessment plan against the current written authorization.",
    "not_reviewed": "Compare the attached evidence with the claim and record an owner decision.",
    "inconclusive": "Record what is uncertain and what approved evidence would resolve it.",
    "no_findings": "Check the authorized assessment plan; an empty record does not demonstrate coverage.",
}
PRIORITIES = {code: index + 1 for index, code in enumerate(NEXT_STEPS)}


def methodology(kind, query):
    plan = classify(query) if query else None
    program = kind == "bug_bounty"
    return {
        "basis": "program_rules_evidence_review" if program else "engagement_scope_evidence_review",
        "guidance": ("Compare the recorded evidence and impact claim with the program's written scope and report criteria."
                     if program else "Compare the recorded evidence with the stated engagement objectives and controls."),
        "specialization": plan.skill if plan and plan.skill in DEFENSIVE_REVIEW_SKILLS else None,
        "needs_focus": bool(plan and plan.kind in {"clarify", "clarify-skill"}),
    }


def finding_progress(ident, evidence):
    review = evidence.review
    distinct = len(evidence.unique)
    gaps = []
    if evidence.invalid:
        gaps.append("integrity_failure")
    if not evidence.complete:
        gaps.append("evidence_window_limited")
    if evidence.complete and not distinct:
        gaps.append("missing_evidence")
    if evidence.stale_review:
        gaps.append("stale_decision")
    if not gaps and review is None:
        gaps.append("not_reviewed")
    if review and review["outcome"] == "inconclusive":
        gaps.append("inconclusive")
    return {
        "finding": ident, "snapshot": evidence.snapshot,
        "owner_decision": review["outcome"] if review else None,
        "distinct_evidence_in_window": distinct, "integrity_failures": evidence.invalid,
        "evidence_window_complete": evidence.complete, "gaps": gaps,
    }


def finding_handoff(progress, task):
    """Explain a next owner action without granting or invoking any capability."""
    gaps = progress["gaps"]
    if any(code in gaps for code in ("integrity_failure", "evidence_window_limited")):
        code, advice = "check_evidence", "Open the finding and review its recorded evidence before continuing."
    elif "missing_evidence" in gaps:
        code, advice = "attach_evidence", (
            "Attach redacted evidence or import an existing approved artifact. "
            "A local inspection still requires its own conversation grant.")
    elif task and task["checkpoint_changed"]:
        code, advice = "replace_stale_task", (
            "The evidence or owner decision changed. Cancel the old task and create a fresh plan if needed.")
    elif task and task["state"] == "running":
        code, advice = "check_task_progress", "Open the finding to check the running task."
    elif task and task["state"] == "awaiting_approval":
        code, advice = "review_task_plan", "Open the finding to review and, if appropriate, approve the task plan."
    elif task and task["state"] == "paused" and task["checkpoint_reason"] == "owner_review_required":
        code, advice = "review_checkpoint", (
            "Open the finding and review the uncertain evidence before deciding whether to continue.")
    elif task and task["state"] in {"paused", "interrupted"}:
        code, advice = "review_resume", "Open the finding to review the checkpoint before authorizing a resume."
    elif task and task["state"] == "ready":
        code, advice = "review_next_step", "Open the finding to review the next local task step."
    elif gaps or progress["owner_decision"] is None:
        code, advice = "review_finding", "Open the finding and record a decision on the current evidence snapshot."
    elif progress["owner_decision"] == "verified":
        code, advice = "draft_or_retain", (
            "Draft the target report or, if useful, approve a private process lesson in the finding.")
    else:
        code, advice = "draft_report", "If ready, draft the target report with the recorded decision."
    return {"code": code, "advice": advice, "task": task}


def summarize(findings, *, truncated, current_plan):
    steps = [(row["gaps"][0], row["finding"]) for row in findings if row["gaps"]]
    if truncated:
        steps.append(("finding_window_limited", None))
    if not current_plan:
        steps.append(("plan_not_current", None))
    if not findings:
        steps.append(("no_findings", None))
    steps.sort(key=lambda step: PRIORITIES[step[0]])
    complete = not truncated and all(row["evidence_window_complete"] for row in findings)
    counts = Counter(row["owner_decision"] or "none" for row in findings)
    status = ("partial_window" if not complete else "no_findings" if not findings else
              "gaps_remain" if steps else "recorded_findings_reviewed")
    return {
        "coverage": {
            "basis": "stored_findings_only", "findings_in_window": len(findings),
            "finding_window_truncated": truncated, "record_window_complete": complete,
            "owner_decisions_in_window": dict(counts), "status": status,
        },
        "recommendations": [{"priority": PRIORITIES[code], "code": code, "finding": ident,
                             "advice": NEXT_STEPS[code]} for code, ident in steps[:5]],
    }
