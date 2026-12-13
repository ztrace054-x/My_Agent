"""Loopback owner UI adapter for durable memory."""

import json
import re

from .memory_capture import candidate, capture, excluded, memory_request
from .memory import IDENT, WORKSPACE_ID, KEEP_EXPIRY, stamp
from .store import Problem

PAGE_SIZE = 20
FIELDS = ("id", "category", "project", "topic", "content", "share", "source", "updated", "expires", "version")


def scope(value):
    return type(value) is str and (not value or IDENT.fullmatch(value) and not WORKSPACE_ID.fullmatch(value))


# Only the signed-in local recall endpoint interprets these wrappers.
# Keep provider retrieval, free topic searches and explicit scopes unchanged.
PROJECT_NAME = r"(?:my |our |the )?(?:project )?([a-z0-9][a-z0-9_ -]{0,63}?)(?: project)?"
PROFILE = r"(?:requirements|details|information|profile|specifications)"
PROJECT_REQUESTS = (
    re.compile(r"what are (?:the |my )?saved " + PROFILE + " for " + PROJECT_NAME),
    re.compile(r"(?:please )?(?:retrieve|show me) " + PROJECT_NAME + " (?:saved )?" + PROFILE
               + " from (?:persistent )?memory"),
    re.compile(r"(?:what do you remember about )?" + PROJECT_NAME
               + r"[?.] (?:retrieve|show me) its (?:saved )?" + PROFILE
               + r" from (?:persistent )?memory(?:[.] (?:please )?do not (?:guess|invent)(?: or invent)?(?: missing information)?)?"),
    re.compile(r"(?:what do you remember about )?(?:my |our |the )?([a-z0-9][a-z0-9_ -]{0,63}) project"),
)
FIELD_REQUEST = re.compile(
    r"(?:please )?tell me the ((?:programming language|language|budget|objective)"
    r"(?: and (?:programming language|language|budget|objective))?) (?:of|for) " + PROJECT_NAME)


def local_recall(memory, text):
    cue = " ".join(text.casefold().split()).rstrip(".!?")
    fields = ""
    if match := FIELD_REQUEST.fullmatch(cue):
        fields, name = match.groups()
    else:
        for pattern in PROJECT_REQUESTS:
            if match := pattern.fullmatch(cue):
                name = match[1]
                break
        else:
            return memory.context(text, [], 3, 1200, shared=False)
    slug = name.replace(" ", "-")
    # Require an exact, unambiguous project. Never fall back from a named
    # request to personal records or a project with a shorter name.
    if not scope(slug) or memory.recall_scope("project " + name) != slug:
        return ""
    return memory.context(fields, [], 3, 1200, shared=False, scope=slug)


def handle(memory, path, data):
    if path == "memory/settings":
        if data:
            if set(data) != {"enabled", "approve"} or type(data["enabled"]) is not bool or data["approve"] is not True:
                raise Problem(400, "memory_settings_approval_required")
            memory.set_capture(data["enabled"])
        return {"enabled": memory.capture_enabled()}

    if path in {"memory/remember", "memory/recall"}:
        text = data.get("text")
        if set(data) != {"text"} or type(text) is not str or not text.strip() or len(text) > 4000:
            raise Problem(400, "invalid_memory_request")
        try:
            text.encode("utf-8")
        except UnicodeError:
            raise Problem(400, "invalid_memory_request") from None
        if path == "memory/remember":
            request = memory_request(text)
            if request is None or excluded(text):
                return {"status": "rejected", "draft": None}
            status = capture(memory, text, explicit=True)
            draft = candidate(text, explicit=True)
            if status in {"saved", "updated", "existing"}:
                # Read through a new transaction before confirming the current value.
                category, project, topic, content, _ = draft
                row = memory.topic_record(category, project, topic)
                if (not row or row["normalized"] != content.casefold()
                        or (row["expires"] and row["expires"] <= stamp())):
                    raise Problem(409, "memory_revision_changed_reload")
                return {"status": status, "draft": None, "project": project, "version": row["version"]}
            return {"status": status, "draft": dict(zip(("category", "project", "topic", "content"), draft)) if draft else None}
        result = local_recall(memory, text)
        return {"records": json.loads(result or "[]")}

    if path == "memory/delete":
        ident, project, version = data.get("id"), data.get("project"), data.get("version")
        if (set(data) != {"id", "project", "version", "approve"} or data["approve"] is not True
                or not scope(project) or type(ident) is not str or len(ident) != 36
                or type(version) is not int or not 1 <= version < 2**63):
            raise Problem(400, "invalid_memory_deletion")
        if not memory.delete(confirmed=True, ident=ident, project=project, version=version):
            raise Problem(409, "memory_revision_changed_reload")
        return {"deleted": ident}

    if path == "memory/list":
        project, offset = data.get("project"), data.get("offset", 0)
        if (set(data) - {"project", "offset"} or not scope(project)
                or type(offset) is not int or not 0 <= offset <= 1_000_000):
            raise Problem(400, "invalid_memory_scope")
        with memory.tx(False) as db:
            rows = db.execute(
                f"SELECT {', '.join(FIELDS)} FROM owner_memories WHERE owner=? AND project=? AND planning IS NULL "
                "ORDER BY updated DESC,id LIMIT ? OFFSET ?",
                (memory.owner, project, PAGE_SIZE + 1, offset),
            ).fetchall()
        return {"records": [dict(row) for row in rows[:PAGE_SIZE]], "more": len(rows) > PAGE_SIZE}

    required = {"category", "project", "topic", "content", "approve", "share"}
    if (not required <= data.keys() or data.keys() - required - {"id", "version", "expires"}
            or data["approve"] is not True or type(data["share"]) is not bool
            or not scope(data["project"])
            or any(type(data[key]) is not str for key in ("category", "topic", "content"))):
        raise Problem(400, "invalid_memory_review")
    ident, version = data.get("id"), data.get("version")
    if ("id" in data or "version" in data) and (
        type(ident) is not str or len(ident) != 36 or type(version) is not int or not 1 <= version < 2**63
    ):
        raise Problem(400, "invalid_memory_revision")
    expires = data.get("expires", KEEP_EXPIRY)
    if expires not in (KEEP_EXPIRY, None) and (type(expires) is not str or len(expires) > 40):
        raise Problem(400, "invalid_memory_expiry")

    try:
        data["content"].encode("utf-8")
        ident = memory.save(data["category"], data["project"], data["topic"], data["content"],
                            confirmed=True, share=data["share"], expires=expires,
                            ident=ident, version=version, via_ui=True)
    except UnicodeError:
        raise Problem(400, "invalid_memory_content") from None
    except ValueError as error:
        # Memory validation errors are static messages and contain no owner content.
        reason = str(error)
        if reason.startswith("Duplicate content"):
            raise Problem(409, "memory_duplicate_review_existing") from None
        if reason.startswith("Manage records with planning"):
            raise Problem(400, "planning_memory_requires_local_cli") from None
        if reason.startswith("Missing memory"):
            raise Problem(409, "memory_revision_changed_reload") from None
        if reason.startswith(("Invalid or potentially sensitive", "Memory must contain")):
            raise Problem(400, "memory_requires_non_sensitive_searchable_text") from None
        raise Problem(400, "invalid_memory_fields_or_sharing") from None
    return {"id": ident}
