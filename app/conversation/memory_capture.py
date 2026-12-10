"""Bounded extraction of owner statements. Never infer verification."""

import hashlib
import re
from datetime import datetime, timedelta, timezone

from app.security.redaction import redact_evidence

from .memory import IDENT, PROJECT_SCOPE, WORKSPACE_ID, prompt_scope, validate_text, words

REMEMBER = re.compile(r"^(?:/remember(?=\s|$)|(?:please )?remember(?:(?: this(?: for future chats)?)?\s*:| that\s+))", re.I)
NAMED = re.compile(r"^for project ([\w -]{1,64}),\s*", re.I)
PROJECT_NOTE = re.compile(
    r"(?:- )?project: *([\w -]{1,64})\n(?:- )?objective: *([^\n]+)\n(?:- )?constraint: *([^\n]+)",
    re.I,
)
FIELDS = (
    (re.compile(r"^my preferred (?:response |reply )?language is\s+\S", re.I), "preference", "language"),
    (re.compile(r"^my (?:preferred )?editor is\s+\S", re.I), "preference", "editor"),
    (re.compile(r"^my (?:preferred )?test runner is\s+\S", re.I), "personal", "test-runner"),
    (re.compile(r"^i prefer\s+\S", re.I), "preference", "preference"),
    (re.compile(r"^(?:my|our|the) goal is\s+\S", re.I), "goal", "goal"),
    (re.compile(r"^(?:the|our|project) objective is\s+\S", re.I), "project", "objective"),
    (re.compile(r"^(?:the|our|project) constraint is\s+\S", re.I), "project", "constraint"),
    (re.compile(r"^we decided\s+\S", re.I), "decision", "decision"),
)
# Additional conservative rejects for automatic retention. The ordinary
# Memory validator still runs and no pattern filter can recognize every secret.
SENSITIVE = re.compile(
    r"https?://|\b[^\s@]+@[^\s@]+\.\w+|\b(?:\d{1,3}\.){3}\d{1,3}\b|"
    r"\d[\d ().+-]{6,}\d|\b(?:credit card|social security|confidential|credentials?|private|oauth|session cookie|access key|client secret|refresh token)\b", re.I
)
TEMPORARY = re.compile(r"\b(?:today|tomorrow|tonight|temporarily|right now|this week|next week)\b", re.I)
EXPERIENCE = re.compile(r"\b(?:verified|confirmed|reproduced|proved|demonstrated|observed|learned)\b", re.I)


def project_slug(label):
    slug = "-".join(label.lower().replace("-", " ").split())
    return slug if IDENT.fullmatch(slug) and not WORKSPACE_ID.fullmatch(slug) else None


def candidate(text, *, explicit=False):
    """Return a typed owner statement or decline uncertain/transient input."""
    text = text.strip()
    if len(text) > 700 or not text or "?" in text:
        return None
    command = REMEMBER.match(text)
    if explicit and not command:
        return None
    if command:
        text = text[command.end():].strip()
    correction = text.casefold().startswith("correction:")
    if correction:
        text = text[len("correction:"):].strip()
    project = prompt_scope(text)
    if project is None or WORKSPACE_ID.fullmatch(project):
        return None
    text = re.sub(PROJECT_SCOPE, " ", text, flags=re.I).strip()
    structured = PROJECT_NOTE.fullmatch(text) if command else None
    if structured:
        name = project_slug(structured[1])
        if not name or (project and project != name):
            return None
        project = name
        text = f"Objective: {structured[2].strip()}. Constraint: {structured[3].strip()}."
    elif named := NAMED.match(text):
        name = project_slug(named[1])
        if not name or (project and project != name):
            return None
        project = name
        text = text[named.end():]
    if (not text or "@project:" in text.casefold() or SENSITIVE.search(text)
            or TEMPORARY.search(text) or EXPERIENCE.search(text) or redact_evidence(text) != text):
        return None
    # Capture one statement, never fenced material, a pasted transcript,
    # or several instructions in a single automatically retained record.
    if "`" in text or "\n" in text or (not structured and re.search(r"[.!;]\s+\S", text)):
        return None
    try:
        content = validate_text(text)
    except ValueError:
        return None
    terms = words(content) - words(project)
    if not terms:
        return None
    if structured:
        return "project", project, "project-context", content, correction
    for cue, category, topic in FIELDS:
        if cue.match(content):
            if not project and category == "decision":
                return None
            return category if project or category != "project" else "personal", project, topic, content, correction
    if not command or correction:
        return None
    digest = hashlib.sha256(content.casefold().encode()).hexdigest()[:12]
    return "project" if project else "personal", project, "note-" + digest, content, False


def capture(memory, text, *, explicit=False):
    parsed = candidate(text, explicit=explicit)
    if not parsed:
        return "review"
    if not memory.capture_enabled():
        return "disabled"
    category, project, topic, content, correction = parsed
    old = memory.topic_record(category, project, topic)
    if old and old["normalized"] == content.casefold():
        return "existing"
    if (old and not correction) or (correction and not old):
        return "review"
    revision = {"ident": old["id"], "version": old["version"]} if old else {}
    try:
        memory.save(category, project, topic, content, confirmed=True, automatic=True,
                    expires=(datetime.now(timezone.utc) + timedelta(days=90)).isoformat(), **revision)
    except ValueError as error:
        if str(error).startswith("Duplicate content"):
            return "existing"
        return "review"
    return "updated" if old else "saved"
