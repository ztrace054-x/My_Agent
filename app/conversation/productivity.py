"""Deterministic, owner-only project review; never writes or feeds a model."""
from datetime import datetime, timedelta, timezone
import re

from .memory import IDENT, PROJECT_SCOPE, WORKSPACE_ID, memory_excerpt, planning_metadata
from .store import Problem
from .task_language import fold_intent

VIEWS = {
    "progress": ("project progress", "show progress", "প্রকল্পের অগ্রগতি", "অগ্রগতি দেখাও",
                 "progreso del proyecto", "muéstrame el progreso"),
    "next": ("next action", "what should i do next", "পরের কাজ কী", "এরপর কী করব",
             "siguiente acción", "qué hago después"),
    "decisions": ("project decisions", "what did we decide", "প্রকল্পের সিদ্ধান্ত",
                  "আমরা কী ঠিক করেছিলাম", "decisiones del proyecto", "qué decidimos"),
}
COMMANDS = {fold_intent(phrase): view for view, phrases in VIEWS.items() for phrase in phrases}
CHAT_VIEWS = {
    "what have we completed": "completed",
    "what's the progress": "progress",
    "what did we decide": "decisions",
    "what should we do next": "next",
}
CHAT_QUERY = re.compile(
    r"(" + "|".join(map(re.escape, CHAT_VIEWS)) + r") for project(?: (.*))?"
)
LIMIT = 6
MAX_ANCHOR_AGE = timedelta(minutes=30)
CATEGORIES = ("project", "goal", "decision", "task")


def current_time():
    return datetime.now(timezone.utc)


def selection(text):
    folded = fold_intent(text)
    tags = re.findall(PROJECT_SCOPE, folded)
    if len(tags) > 1 or (tags and not IDENT.fullmatch(tags[0])):
        return None, None
    phrase = re.sub(PROJECT_SCOPE, "", folded).strip().lstrip("¿¡").rstrip(".!?।").strip()
    return COMMANDS.get(phrase), tags[0] if tags else None


def chat_selection(text):
    match = CHAT_QUERY.fullmatch(re.sub(r"[.!?]+$", "", fold_intent(text).replace("’", "'")))
    if not match:
        return None, None
    phrase, project = match.groups()
    return CHAT_VIEWS[phrase], project if project and IDENT.fullmatch(project) else None


def recent_project(db, conversation, at):
    row = db.execute("""SELECT m.text,m.time,
        EXISTS(SELECT 1 FROM messages a WHERE a.chat=m.chat AND a.request=m.request
                    AND a.role='assistant' AND a.state='completed') AS closed
        FROM messages m WHERE m.chat=? AND m.role='user' ORDER BY m.seq DESC LIMIT 1""",
                     (conversation,)).fetchone()
    if not row or not row["closed"]:
        return None
    try:
        age = at - datetime.fromisoformat(row["time"])
    except (TypeError, ValueError):
        return None
    if not timedelta(0) <= age <= MAX_ANCHOR_AGE:
        return None
    intent, project = selection(row["text"])
    return project if intent else None


def card(row, at):
    entry = memory_excerpt(row)
    entry["excerpt_truncated"] = len(entry["content"]) > 320
    entry["content"] = entry["content"][:320]
    meta = planning_metadata(row["planning"], None)
    if meta is not None:
        due = datetime.fromisoformat(meta["due"]) if meta["due"] else None
        entry["planning"] = meta | {"overdue": bool(due and due < at and meta["state"] != "done")}
    else:
        entry["planning"] = None
    return entry


def projection(db, owner, project, at, view):
    iso = at.isoformat(timespec="microseconds")
    scope = "owner=? AND project=? AND (expires IS NULL OR expires>?) AND source IN ('owner-cli','owner-feedback','owner-ui')"
    args = (owner, project, iso)
    rows = {}
    chosen = {"decisions": ("decision",), "next": ("project", "goal"), "completed": ()}.get(view, CATEGORIES)
    for category in chosen:
        rows[category] = [card(row, at) for row in db.execute(
            "SELECT * FROM owner_memories WHERE " + scope + " AND category=? ORDER BY updated DESC,id LIMIT ?",
            (*args, category, LIMIT))]
    if view == "decisions":
        return {"decisions": rows["decision"]}

    # Compute counts and choose a recommendation across the whole scoped task
    # set so a recent record cannot hide an older due task.
    due, state = "json_extract(planning,'$.due')", "json_extract(planning,'$.state')"
    work = scope + " AND category='task'"
    counts = {row["status"]: row["total"] for row in db.execute(
        f"""SELECT coalesce({state},'untracked') AS status,count(*) AS total
             FROM owner_memories WHERE {work} GROUP BY status""", args)}
    if view == "completed":
        completed = db.execute(
            f"""SELECT * FROM owner_memories WHERE {work} AND {state}='done'
                ORDER BY updated DESC,id LIMIT ?""", (*args, LIMIT))
        return {"task_counts": counts, "recent_tasks": [card(row, at) for row in completed]}
    eligible = work + f" AND {state} IN ('open','in_progress')"
    candidate = db.execute(f"""
        SELECT * FROM owner_memories WHERE {eligible}
        ORDER BY CASE WHEN {due}<? THEN 0 ELSE 1 END,
                 CASE json_extract(planning,'$.priority') WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
                 {due} IS NULL,{due},updated DESC,id LIMIT 1""", (*args, iso)).fetchone()
    if candidate is not None:
        task = card(candidate, at)
        suggestion = {"action": "review_overdue_task" if task["planning"]["overdue"] else "review_next_task",
                      "task": task}
    elif counts.get("blocked"):
        suggestion = {"action": "review_blocked_tasks"}
    else:
        suggestion = {"action": "record_next_task" if rows["goal"] or rows["project"] else "no_recorded_plan"}
    result = {"task_counts": counts, "next_action": suggestion}
    if view == "next":
        return result
    return result | {"projects": rows["project"], "goals": rows["goal"],
                     "decisions": rows["decision"], "recent_tasks": rows["task"]}


def review(engine, body):
    query, conversation = body.get("query"), body.get("conversation")
    if (body.keys() - {"query", "conversation"} or type(query) is not str or not 1 <= len(query) <= 240
            or ("conversation" in body and (type(conversation) is not str
                                             or not WORKSPACE_ID.fullmatch(conversation)))):
        raise Problem(400, "invalid_productivity_query")
    view, project = selection(query)
    chat_view = None
    if view is None:
        chat_view, project = chat_selection(query)
        view = chat_view
    if view is None:
        raise Problem(400, "unrecognized_productivity_intent")
    at = current_time()
    with engine.store.tx(False) as db:
        if not project and conversation is not None and chat_view is None:
            project = recent_project(db, conversation, at)
        if not project:
            raise Problem(400, "explicit_project_required")
        result = projection(db, engine.memory.owner, project, at, view)
        if WORKSPACE_ID.fullmatch(project):
            engine.planner.ws._project(db, project)
            if view != "decisions":
                result["assessment_tasks"] = engine.planner.productivity_progress(
                    db, project, at.timestamp(), completed_only=view == "completed")
    return {"project": project, "view": view, "as_of": at.isoformat(),
            "advisory_only": True, **result}
