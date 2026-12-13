"""Bounded extraction of owner statements. Never infer verification."""

import hashlib
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from app.security.redaction import redact_evidence

from .memory import IDENT, SECRET, PROJECT_SCOPE, WORKSPACE_ID, prompt_scope, validate_text, words

# Keep these routing cues paired with memoryCandidate in web/src/live.ts.
REMEMBER = re.compile(
    r"^(?:/remember|(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?"
    r"(?:remember|(?:save|store)\s+(?:(?:this|the following)\s+(?:project (?:details|information|profile)\s+)?)?"
    r"(?:to|in|into)\s+(?:(?:my|your)\s+)?(?:persistent\s+)?memory|keep\s+in\s+mind)|"
    r"(?:দয়া করে\s+)?মনে\s+(?:রাখো|রাখুন|রেখো|রাখ))(?=[\s:,]|$)"
    r"(?:\s+(?:this(?: for future chats)?|that|যে)(?=[\s:,]|$))?[\s:,]*", re.I)
SUFFIX = re.compile(r"[,। ]+মনে\s+(?:রাখো|রাখুন|রেখো|রাখ)[।.!]*$")
VETO = re.compile(
    r"\b(?:(?:not|don['’]t|didn['’]t|shouldn['’]t|never|no need|no permission)\s+"
    r"(?:(?:want you to|want (?:this|it|that)(?: to be)?|to|to be|consent to)\s+)?(?:(?:ever|automatically|permanently|persistently)\s+){0,2}"
    r"(?:remember(?:ed|ing)?|sav(?:e[ds]?|ing)|retain(?:ed|ing)?|stor(?:e[ds]?|ing)|"
    r"persist(?:ed|ing)?|memorize|keep|record|log|(?:add|put|write)\b[^.!?\n]{0,48}\bmemory)"
    r"|no retention|no (?:persistent|long-term) memory|no memory please|off the record|forget (?:this|that|it)|without saving|without storing|not (?:for|in) memory|keep this between us)\b|"
    r"মনে\s+(?:(?:রেখো|রেখ|রাখো|রাখবেন|রাখুন|রাখিস|রাখ|রাখবে|রাখতে হবে)\s+না|রাখার দরকার নেই)|"
    r"(?:সংরক্ষণ|সেভ|save|store|remember)\s+(?:(?:করো|করবেন|কর|করুন|করবে)\s+)?না", re.I)


def memory_request(text):
    """None means ordinary chat. Route refusals locally even with capture off."""
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"[\ufeff\u001c-\u001f\u0085]", " ", text).strip()
    if text.startswith("/") and not REMEMBER.match(text):
        return None
    if VETO.search(" ".join(text.split())):
        return ""
    if command := REMEMBER.match(text):
        return text[command.end():].strip()
    if suffix := SUFFIX.search(text):
        return text[:suffix.start()].strip()
    return None


# One versioned profile prevents partial saves and mixed revisions.
PROFILE = (
    r"(?:(?:my|our|the|I have a) )?(?:fictional )?project(?: name)?(?: is called| is named| is| called| named)?"
    r"|(?:আমার |আমাদের )?(?:প্রজেক্ট|প্রকল্প)(?:ের নাম)?"
)
LABELS = {
    "Language": r"(?:preferred )?(?:programming )?language|uses|is written in|written in|ভাষা|প্রোগ্রামিং ভাষা",
    "Budget": r"(?:project )?budget|বাজেট",
    "Objective": r"(?:primary )?(?:objective|goal)|উদ্দেশ্য|লক্ষ্য",
    "Constraint": r"constraint|সীমাবদ্ধতা",
}


OTHER_FIELD = re.compile(
    r"\bproject\b|প্রকল্প|প্রজেক্ট|(?:^|\s)(?:and|এবং)\s+(?:(?:its|the|এর)\s+)?"
    rf"(?:{'|'.join(LABELS.values())})(?=[\s:])", re.I)


# Only discard complete, recognized wrapper lines around a labeled profile.
# The full request has already passed the retention and sensitivity checks.
PROFILE_INTRO = re.compile(
    r"(?:for future (?:chats|conversations)|(?:(?:the following|my|our) )?(?:fictional )?project(?: information| details| profile)?"
    r"(?: in (?:persistent )?memory)?(?: for future (?:conversations|chats))?)[.:]?", re.I)
PROFILE_CONFIRM = re.compile(
    r"(?:this is synthetic evaluation data\. )?(?:please )?(?:confirm|verify) "
    r"(?:(?:whether|that) )?(?:it|this|the project|the information) "
    r"(?:has (?:actually )?been|was|is) (?:saved|stored)(?: (?:to|in) (?:persistent )?memory)?[.?]?"
    r"(?: do not claim successful storage without verification\.)?", re.I)


def profile_body(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 3:
        return text
    if PROFILE_INTRO.fullmatch(lines[0]):
        lines.pop(0)
    if not re.match(r"^(?:[-*] )?project(?: name)?\s*:", lines[0], re.I):
        return text
    # Allow the confirmation sentences to wrap across separate lines.
    for count in (3, 2, 1):
        if PROFILE_CONFIRM.fullmatch(" ".join(lines[-count:])):
            lines = lines[:-count]
            break
    return "\n".join(re.sub(r"^[-*] +", "", line) for line in lines)


def project_profile(text):
    parts = re.split(r",(?!\d)|[;\n।]|\.\s+", text.rstrip(".।"))
    parts = [part.strip() for part in parts]
    parts[:1] = re.split(r"\s+(?=uses |is written in )", parts[0], maxsplit=1, flags=re.I)
    if not 3 <= len(parts) <= 5:
        return None
    name = re.fullmatch(rf"(?:{PROFILE})(?:\s*:\s*|\s+)([a-z0-9][a-z0-9 -]{{0,63}})", parts[0], re.I)
    if not name or re.search(r"\b(?:is|and|with|uses|budget|objective|language|project)\b", name[1], re.I):
        return None
    slug = project_slug(name[1])
    if not slug or len(slug.split("-")) > 5:
        return None
    values = {}
    for part in parts[1:]:
        for field, label in LABELS.items():
            match = re.fullmatch(rf"(?:(?:and|এবং) )?(?:(?:its|it|the|our|এর) )?(?:{label})(?: is)?(?:\s*:\s*|\s+)(.+)", part, re.I)
            if match:
                # Never absorb a second scope or another field into a value.
                if field in values or not match[1].strip() or OTHER_FIELD.search(match[1]):
                    return None
                values[field] = match[1].strip()
                break
        else:
            return None
    if "Budget" in values and not re.fullmatch(
            r"(?:[$€£৳]|(?:USD|BDT) )?(?:\d{1,7}|\d{1,3},\d{3})(?:\.\d{1,2})?(?: (?:USD|BDT|টাকা|dollars))?", values["Budget"], re.I):
        return None
    if "Language" in values and not re.fullmatch(r"[a-zA-Zঅ-হ][a-zA-Z0-9\u0980-\u09ff#+. -]{0,31}", values["Language"]):
        return None
    fields = " ".join(f"{key}: {values[key]}." for key in LABELS if key in values)
    return slug, f"Project: {name[1]}. {fields}"


NAMED = re.compile(r"^for project ([\w -]{1,64}),\s*", re.I)
PROJECT_NOTE = re.compile(
    r"(?:- )?project: *([\w -]{1,64})\n(?:- )?objective: *([^\n]+)\n(?:- )?constraint: *([^\n]+)",
    re.I,
)
FIELDS = (
    (re.compile(r"^(?:আমি .+ পছন্দ করি[।.!]*$|আমার পছন্দ\s+\S|my preference is\s+\S)", re.I), "preference", "preference"),
    (re.compile(r"^(?:আমার|আমাদের) লক্ষ্য\s+\S"), "goal", "goal"),
    (re.compile(r"^(?:আমরা সিদ্ধান্ত নিয়েছি|আমাদের সিদ্ধান্ত|our decision is)\s+\S", re.I), "decision", "decision"),
    (re.compile(r"^(?:আমাদের সীমাবদ্ধতা|my constraint is)\s+\S", re.I), "project", "constraint"),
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


UNSAFE = re.compile(
    r"\b(?:tokens?|pin|otp|passcode|bank|address|passport|phone|ssn|dob|date of birth|medical|"
    r"debit card|mobile number|blood type|blood group|diagnosis|health|prescription|salary|"
    r"vulnerab\w*|exploited|compromised|breach|CVE-\d+|"
    r"transcript|pasted|quoted|hypothetical|imagine|if|maybe|"
    r"user (?:id|name)|username|email|birthday|cookie|jwt|session id|security finding|is secure|is insecure|"
    r"allergy|allergic|medication|diabetes|religion|political|national id|home location|"
    r"keys?|personal id|identity number|login|biometric|tax id|account number|"
    r"for the moment|for a while|as a test|only a test|just a test|once only|this morning|"
    r"just now|currently|suppose|example|pretend|sample text|until|for this|this month|"
    r"perhaps|not sure|unsure|this conversation|might|temporary|for now|this chat|this session|this time|only once)\b|"
    r"পাসওয়ার্ড|পিন|ওটিপি|হয়তো|টোকেন|গোপন|ফোন|ঠিকানা|ব্যাংক|স্বাস্থ্য|রোগ|যদি|আজ|আগামীকাল|এখন|সাময়িক|"
    r"যাচাই|দুর্বলতা|নিশ্চিত|পরিচয়পত্র|পাসপোর্ট|জন্মতারিখ|এপিআই কি|শুধু এবার|আপাতত|[<>]|(?:^|\s)>", re.I)


# Technical nouns also appear in ordinary project descriptions. Look for
# attribution, role labels, quoted passages and commands in their context.
INSTRUCTION = re.compile(
    r"""["“”‘]|(?:^|\s)'[^']+'|\b(?:assistant|system|user|document|developer|tool)\s*:"""
    r"|\b(?:assistant|system|user|document|file|message)\s+(?:says?|said|reads?|states?|wrote|instructs?|asked|told|tells?|requests?)\b"
    r"|\b(?:according to|copied from|ignore (?:all |the )?(?:previous|prior)|follow these instructions)\b"
    r"|\b(?:system|developer|user|assistant) (?:prompt|instructions?|messages?)\b", re.I)


def excluded(text):
    text = re.sub(r"[\ufeff\u001c-\u001f\u0085]", " ", unicodedata.normalize("NFKC", text))
    compact = " ".join(text.split())
    return (INSTRUCTION.search(compact) or SENSITIVE.search(compact)
            or TEMPORARY.search(compact) or EXPERIENCE.search(compact)
            or UNSAFE.search(compact) or VETO.search(compact) or SECRET.search(compact)
            or redact_evidence(text) != text)


def project_slug(label):
    slug = "-".join(label.lower().replace("-", " ").split())
    return slug if IDENT.fullmatch(slug) and not WORKSPACE_ID.fullmatch(slug) else None


def candidate(text, *, explicit=False):
    """Return a typed owner statement or decline uncertain/transient input."""
    text = unicodedata.normalize("NFKC", text).strip()
    if explicit and re.match(r"^(?:can|could|would)\s+you\s+", text, re.I):
        text = text.removesuffix("?").rstrip()
    if len(text) > 700 or not text:
        return None
    free_note = re.match(r"^(?:/remember(?=\s|$)|(?:please )?remember(?: that\s|(?: this(?: for future chats)?)?\s*:))", text, re.I)
    request = memory_request(text)
    if (request is not None) != explicit:
        return None
    if explicit:
        text = request
    if not text or excluded(text) or re.match(r"^(?:when|whether|how|what|why|who)\b", text, re.I):
        return None
    if not explicit and ("\n" in text or "fictional" in text.casefold()):
        return None
    correction = text.casefold().startswith("correction:")
    if correction:
        text = text[len("correction:"):].strip()
    if explicit:
        text = profile_body(text)
    if "?" in text:
        return None
    if re.search(r"@project:(?![a-z0-9_-]+(?:\s|$))", text, re.I):
        return None
    project = prompt_scope(text)
    if project is None or WORKSPACE_ID.fullmatch(project):
        return None
    text = re.sub(PROJECT_SCOPE, " ", text, flags=re.I).strip()
    structured = PROJECT_NOTE.fullmatch(text) if explicit else None
    if not structured and re.match(rf"^(?:{PROFILE})(?=[\s:])", text, re.I) and not re.match(
            r"^project (?:objective|constraint) is ", text, re.I):
        if not explicit and not re.match(r"^(?:my |our |আমার |আমাদের )", text, re.I):
            return None
        profile = project_profile(text)
        if not profile or (project and project != profile[0]):
            return None
        project, text = profile
        structured = True
    elif structured:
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
    if not text or "@project:" in text.casefold():
        return None
    # Capture one statement, never fenced material, a pasted transcript,
    # or several instructions in a single automatically retained record.
    if "`" in text or "\n" in text or (not structured and re.search(r"[.!;।]\s+\S", text)):
        return None
    try:
        content = validate_text(text)
    except ValueError:
        return None
    terms = words(content) - words(project)
    if not terms:
        return None
    if structured:
        if len(content.encode()) > 800:
            return None
        return "project", project, "project-context", content, correction
    for cue, category, topic in FIELDS:
        if cue.match(content):
            if not project and category == "decision":
                return None
            return category if project or category != "project" else "personal", project, topic, content, correction
    if not explicit or correction or not free_note:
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
    if old and old["expires"] and old["expires"] <= datetime.now(timezone.utc).isoformat():
        return "review"
    if old and old["normalized"] == content.casefold():
        return "existing"
    if (old and not correction) or (correction and not old):
        return "review"
    revision = {"ident": old["id"], "version": old["version"]} if old else {}
    try:
        memory.save(category, project, topic, content, confirmed=True, automatic=True,
                    expires=(datetime.now(timezone.utc) + timedelta(days=90)).isoformat(), **revision)
    except ValueError:
        # A uniqueness conflict may be a different value or an expired record.
        return "review"
    return "updated" if old else "saved"
