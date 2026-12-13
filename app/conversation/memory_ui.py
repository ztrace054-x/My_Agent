"""Loopback owner UI adapter for durable memory."""

import json

from .memory_capture import candidate, capture, excluded, memory_request
from .memory import IDENT, WORKSPACE_ID, KEEP_EXPIRY, stamp
from .store import Problem

PAGE_SIZE = 20
FIELDS = ("id", "category", "project", "topic", "content", "share", "source", "updated", "expires", "version")


def scope(value):
    return type(value) is str and (not value or IDENT.fullmatch(value) and not WORKSPACE_ID.fullmatch(value))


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
        result = memory.context(text, [], 3, 1200, shared=False)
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
