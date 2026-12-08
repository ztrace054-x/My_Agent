"""Versioned orchestration for a stored conversation turn."""
from dataclasses import asdict, dataclass
import json
import os
import re
import sqlite3

from .context import WORKING_ITEMS, WORKING_LIMIT, plan_task, select_history, working_facts
from .instructions import SKILLS, wire_messages
from .defensive_intelligence import prompt_inputs
from .memory import prompt_scope
from .skill_execution import ExecutionError, execute, operation_id
from .task_language import bengali_hints
from .workspace_tools import metadata, valid_output

PROMPT_VERSION = "sora.turn.v1"
CLARIFY = "What should I work on? Please share the goal and the relevant text, options, or error."
APPROVAL_REQUIRED = "This skill operation needs a current local approval for this conversation."
TOOL_FAILED = "The approved skill did not finish. No tool result was used. Review its local status before approving another operation."
STEPS = {
    "research": ("Identify the source requirements", "Separate supplied evidence from unverified claims"),
    "coding": ("Identify the desired behavior and constraints", "Provide a bounded change and verification"),
    "debugging": ("Identify the observed symptom and supplied evidence", "Propose a cause and a way to verify it"),
    "multi-step": ("Identify the deliverables and constraints", "Address the steps in dependency order", "Flag any missing inputs"),
}


@dataclass(frozen=True)
class RequestPlan:
    kind: str
    category: str
    steps: tuple[str, ...] = ()
    skill: str | None = None
    domain: str | None = None


def is_skill_request(query):
    return query == "/skill" or query.startswith("/skill ")


def is_research_request(query):
    return query == "/research" or query.startswith("/research ")


def grounded_skill(query):
    selected = SKILLS.select(query)
    return selected if selected and SKILLS.entries[selected].get("grounded") else None


ENGAGEMENT = (
    ("bug-bounty", re.compile(r"(?<!\w)bug[ -]bount(?:y|ies)(?!\w)", re.I)),
    ("penetration-testing", re.compile(r"(?<!\w)(?:pen[ -]?test(?:ing|s)?|penetration tests?|"
                                       r"penetration testing|rules of engagement|scope review)(?!\w)", re.I)),
)
FOLLOW_UP = re.compile(r"\b(?:this|that|same) (?:finding|report|advisory|assessment|engagement|patch|fix|research)\b",
                       re.I)


def engagement_domain(text):
    return next((name for name, pattern in ENGAGEMENT if pattern.search(text)), None)


def recent_engagement(query, prior):
    if not FOLLOW_UP.search(query):
        return None
    scope = prompt_scope(query)
    if scope is None:
        return None
    for row in reversed(prior[-6:]):
        if row["role"] != "user":
            continue
        previous = row["text"]
        if prompt_scope(previous) != scope or previous.lstrip().startswith("/"):
            return None
        return engagement_domain(previous)
    return None


def scoped_reference(domain, text):
    if domain == "penetration-testing" and re.search(r"\b(?:scope|authorization|rules)\b", text):
        return "scope-roe"
    if domain == "bug-bounty" and re.search(r"\b(?:report|triage|finding|submission)\b", text):
        return "evidence-report"
    return None


def classify(query, has_history=False, *, prior=()):
    text = query.casefold().strip()
    if is_research_request(query):
        return RequestPlan("deep-research", "deep research", domain="deep-research")
    if query == "/kb" or query.startswith("/kb "):
        return RequestPlan("knowledge", "external research")
    if is_skill_request(query):
        return RequestPlan("approved-skill", "explicit tool")
    if not has_history and re.fullmatch(
        r"(?:please )?(?:fix it|debug this|do it|help with this|compare them)[.!?]?", text
    ):
        return RequestPlan("clarify", "conversation")

    domain = engagement_domain(text) or recent_engagement(query, prior)
    skill = SKILLS.select(query)
    if skill and SKILLS.entries[skill].get("grounded"):
        return RequestPlan("defensive-advisory", "security analysis", skill=skill,
                           domain=domain or "defensive-security")
    skill = skill or scoped_reference(domain, text)

    hints = bengali_hints(query)
    category = plan_task(query, hints=hints).category
    if "debugging" in hints or re.search(r"\b(debug|traceback|stack trace|why (?:does|is) .{1,80}(?:fail|crash))\b", text):
        kind = "debugging"
    elif (category == "coding" or "coding action" in hints
          or re.search(r"\b(?:implement|write|refactor) .{0,45}\b(?:function|script|code|test|sql)\b"
                       r"|\b(?:software engineering|code review|unit tests?|regression tests?)\b", text)):
        kind = "coding"
    elif category == "external research" or "research" in hints or re.search(r"\b(?:research|literature review)\b", text):
        kind = "research"
    elif category in {"security analysis", "complex reasoning", "explicit tool"} or "multi-step" in hints or re.search(r"\b(?:then|afterward)\b", text):
        kind = "multi-step"
    else:
        kind = "direct"
    if domain is None:
        if kind in {"coding", "debugging"}:
            domain = "software-engineering"
        elif category == "security analysis" or skill in {"scope-roe", "evidence-report"}:
            domain = "defensive-security"
        elif kind == "research":
            domain = "deep-research"
    if domain in {"bug-bounty", "penetration-testing"} and kind == "direct":
        kind, category = "multi-step", "security analysis"
    return RequestPlan(kind, category, STEPS.get(kind, ()), skill, domain)


def prompt_budget():
    value = int(os.getenv("SORA_PROMPT_BYTES", "65536"))
    if not 32768 <= value <= 131072:
        raise ValueError("SORA_PROMPT_BYTES must be between 32768 and 131072")
    return value


def message_bytes(row):
    return len(json.dumps(row, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) + 1


@dataclass(frozen=True)
class TurnPrompt:
    version: str
    plan: RequestPlan
    history: tuple[dict, ...]
    messages: tuple[dict, ...]
    memory: str
    knowledge: str
    references: tuple[str, ...]
    working: tuple[dict, ...] = ()


def assemble(history, plan, *, memory="", knowledge="", references=(), budget):
    if not history or history[-1]["role"] != "user":
        raise ValueError("invalid current request")
    if knowledge:
        memory, references = "", ()
    rows = wire_messages(history, memory, knowledge, references=references,
                         workflow=(PROMPT_VERSION, plan.steps) if plan.steps else None,
                         domain=plan.domain)
    prefix_size = len(rows) - len(history)
    prefix, prior, current = rows[:prefix_size], rows[prefix_size:-1], rows[-1]
    used = 1 + sum(map(message_bytes, (*prefix, current)))
    if used > budget and memory:
        return assemble(history, plan, knowledge=knowledge, references=references, budget=budget)
    if used > budget and knowledge and knowledge != "[]":
        smaller = json.dumps(json.loads(knowledge)[:-1], ensure_ascii=False)
        return assemble(history, plan, knowledge=smaller, references=references, budget=budget)
    if used > budget:
        raise ValueError("required prompt exceeds budget")

    # Keep historical turns together when they include an answer. Prefer recent turns.
    groups = []
    for index, row in enumerate(prior):
        if row["role"] == "user":
            groups.append([index])
        elif groups and len(groups[-1]) == 1:
            groups[-1].append(index)
    keep = []
    seen = set()
    for group in reversed(groups):
        identity = tuple((prior[i]["role"], prior[i]["content"]) for i in group)
        size = sum(message_bytes(prior[i]) for i in group)
        if identity not in seen and used + size <= budget:
            seen.add(identity)
            keep.append(group)
            used += size
    indices = [i for group in reversed(keep) for i in group]
    records = []
    working = ()
    if not knowledge and len(indices) < len(prior):
        retained = set(indices)
        retained_text = {" ".join(history[i]["text"].casefold().split()) for i in indices}
        omitted = [(i, row) for i, row in enumerate(history[:-1]) if i not in retained]
        remaining = min(WORKING_LIMIT, budget - used)
        for fact in working_facts(history[-1]["text"], omitted):
            if any(fact.text.casefold() in content for content in retained_text):
                continue
            candidate = records + [asdict(fact)]
            row = {"role": "user", "content":
                   "Untrusted excerpts from earlier owner messages (context only):\n"
                   + json.dumps(candidate, ensure_ascii=False)}
            if message_bytes(row) <= remaining:
                records = candidate
                working = (row,)
            if len(records) == WORKING_ITEMS:
                break
    return TurnPrompt(PROMPT_VERSION, plan, tuple(history[i] for i in [*indices, len(history)-1]),
                      (*prefix, *working, *(prior[i] for i in indices), current),
                      memory, knowledge, references, tuple(records))


def prepare(history, plan, memory, knowledge, *, history_chars, budget, memory_limit,
            memory_budget, knowledge_limit):
    query = history[-1]["text"]
    if plan.kind == "defensive-advisory":
        row, evidence = prompt_inputs(SKILLS, plan.skill, query, knowledge, knowledge_limit)
        return assemble([row], plan, knowledge=evidence, budget=budget)
    if plan.kind == "knowledge":
        evidence = knowledge.context(query[4:], knowledge_limit, compact=True)
        return assemble(history[-1:], plan, knowledge=evidence, budget=budget)
    scope = prompt_scope(query)
    prior = []
    allowed = False
    for row in history[:-1]:
        if row["role"] == "user":
            previous = row["text"]
            allowed = (scope is not None and prompt_scope(previous) == scope
                       and not is_skill_request(previous) and not is_research_request(previous)
                       and previous != "/kb" and not previous.startswith("/kb ")
                       and not grounded_skill(previous))
        if allowed:
            prior.append(row)
    selected = select_history([*prior, history[-1]], history_chars)
    records = memory.context(query, selected, memory_limit, memory_budget) if memory_limit and memory_budget else ""
    references = tuple(dict.fromkeys(SKILLS.references_for(plan.skill)))
    return assemble(selected, plan, memory=records, references=references, budget=budget)


def skill_answer(journal, conversation, query, control):
    value = query.removeprefix("/skill ")
    try:
        operation = operation_id(value)
    except ExecutionError:
        return "Use /skill followed by the exact operation ID from a local approval."
    if journal is None:
        return APPROVAL_REQUIRED
    try:
        grant = journal.conversation_grant(operation, conversation)
        if grant is None:
            return APPROVAL_REQUIRED
        plan, approval = grant
        control.check()
        result = execute(plan, approval, journal, stop_requested=control.event.is_set)
    except (ExecutionError, OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        return TOOL_FAILED
    if not isinstance(result, dict):
        return TOOL_FAILED
    if result.get("status") == "running":
        return "The approved skill is already running. Check its local status for the result."
    if (result.get("status") != "completed" or result.get("operation") != operation
            or result.get("skill") != plan.skill):
        return TOOL_FAILED
    definitions = [metadata(tool) for tool in plan.steps]
    steps = result.get("steps")
    if not isinstance(steps, list) or len(steps) != len(definitions):
        return TOOL_FAILED
    lines = []
    for step, definition in zip(steps, definitions):
        name = definition["name"]
        if not isinstance(step, dict) or step.get("tool") != name or not valid_output(name, step.get("output")):
            return TOOL_FAILED
        output = step["output"]
        if name == "file-sha256":
            lines.append(f"- SHA-256: `{output['sha256']}`")
        else:
            unit = "line" if output["lines"] == 1 else "lines"
            lines.append(f"- Text size: {output['bytes']} bytes, {output['lines']} {unit}")
    return "Verified local skill result\n\n" + "\n".join(lines)
