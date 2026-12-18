"""Versioned orchestration for a stored conversation turn."""
from dataclasses import asdict, dataclass
import json
import os
import re
import sqlite3

from app.security.redaction import redact_evidence

from .context import WORKING_ITEMS, WORKING_LIMIT, plan_task, select_history, working_facts
from .instructions import SECURITY_PROFILES, SKILLS, wire_messages
from .defensive_intelligence import prompt_inputs
from .memory import PROJECT_SCOPE, prompt_scope
from .routing import local_reply
from .skill_execution import ExecutionError, execute, operation_id
from .task_language import bengali_hints, fold_intent
from .tokenizer import contains_phrase, word_tokens
from .workspace_tools import ARTIFACT_NAMES, metadata, valid_output

PROMPT_VERSION = "sora.turn.v1"
CLARIFY = "What should I work on? Please share the goal and the relevant text, options, or error."
CLARIFY_SKILL = "I see more than one requested analysis. Which one should I do first?"
APPROVAL_REQUIRED = "This skill operation needs a current local approval for this conversation."
TOOL_FAILED = "The approved skill did not finish. No tool result was used. Review its local status before approving another operation."
STEPS = {
    "research": ("Identify the source requirements", "Separate supplied evidence from unverified claims"),
    "coding": ("Identify the desired behavior and constraints", "Provide a bounded change and verification"),
    "debugging": ("Identify the observed symptom and supplied evidence",
                  "Locate the failing step. Give a minimal correction and a regression check. Label untested causes"),
    "multi-step": ("Identify the deliverables and constraints", "Address the steps in dependency order", "Flag any missing inputs"),
}


@dataclass(frozen=True)
class RequestPlan:
    kind: str
    category: str
    steps: tuple[str, ...] = ()
    skill: str | None = None
    domain: str | None = None
    isolated: bool = False


PUBLIC_LOOKUPS = (
    ("github-repo", re.compile(
        r"(?:(?:read|fetch|get|open|show|look up) (?:the )?(?:public )?github repo(?:sitory)?"
        r"|(?:public )?github repo(?:sitory)? metadata for)(?: (.+))?", re.I),
     ("repository",), re.compile(r"(\S+)"),
     "Use Show GitHub repository OWNER/REPO for public metadata."),
    ("github", re.compile(r"(?:read|fetch|get|open) (?:the )?(?:public )?github file(?: (.+))?", re.I),
     ("repository", "path", "commit"), re.compile(r"(\S+) (\S+) (?i:at) ([0-9a-f]{40})"),
     "Use Read GitHub file OWNER/REPO PATH at FULL_COMMIT_SHA. Only public UTF-8 files up to 32 KiB."),

    ("open-meteo", re.compile(r"(?:(?:what(?:'s| is) (?:the )?|show (?:me )?(?:the )?)?"
                              r"(?:current )?weather)(?:\s+(?:at|for|in)\s+(.+))?", re.I),
     ("latitude", "longitude"),
     re.compile(r"(?:coordinates\s+)?([+-]?\d+(?:\.\d+)?)\s*[, ]\s*([+-]?\d+(?:\.\d+)?)", re.I),
     "Give the public latitude and longitude, for example “Weather at 12.50, -34.10”."),
    ("crossref", re.compile(r"(?:(?:what(?:'s| is) (?:the )?)?doi|(?:look up|find|show(?: me)?) (?:the )?"
                            r"(?:(?:publication|paper|research) (?:metadata (?:for|by) )?)?doi"
                            r"|(?:publication|paper|research) metadata (?:for|by)(?: doi)?)"
                            r"(?=\s|:|$)(?:\s*:\s*|\s+)?(.*)", re.I),
     ("doi",), re.compile(r"(?:https://doi\.org/)?(10\.[^\s]+)", re.I),
     "Give the public DOI, for example “Look up DOI 10.9999/example”."),
    ("npm", re.compile(r"(?:npm(?: (?:package|metadata|version)(?: for)?)?"
                        r"|(?:(?:what(?:'s| is) (?:the )?|show (?:me )?(?:the )?)?"
                        r"latest (?:npm(?: package)? version|version (?:of|for) npm(?: package)?)(?: (?:for|of))?))"
                        r"(?:\s+(.+))?", re.I),
     ("package",), re.compile(r"(@?[a-z0-9][a-z0-9._/-]*)"),
     "Give the public npm package name, for example “Latest npm version of @scope/package”."),
)
CURRENCY_CONVERT = re.compile(r"convert(?:\s+(.+))?", re.I)
CURRENCY_RATE = re.compile(r"(?:(?:what(?:'s| is) (?:the )?|show (?:me )?(?:the )?)?"
                           r"(?:reference )?(?:exchange|currency) rates?)"
                           r"(?:\s+(?:for\s+|from\s+|between\s+)?(.+))?", re.I)
CURRENCY_PAIR = re.compile(r"([a-z]{3})\s*(?:\bto\b|/|\bin\b|\band\b)\s*([a-z]{3})", re.I)


def public_lookup_intent(query):
    """Match explicit English lookup forms without reading conversation context."""
    text = query.strip().rstrip("?").strip()
    text = re.sub(r"^(?:please |can you |could you )", "", text, count=1, flags=re.I)
    readme = re.fullmatch(r"(?:read|fetch|get|open) (?:the )?(?:readme from github|github readme) for (\S+) at (\S+)", text, re.I)
    if readme:
        text = f"Read GitHub file {readme[1]} README.md at {readme[2]}"
    for source, pattern, fields, arguments, help_text in PUBLIC_LOOKUPS:
        if match := pattern.fullmatch(text):
            if source == "npm" and re.match(r"npm (?:install|run|test|ci|publish|audit|init|update|exec|uninstall)\b", text, re.I):
                return None
            supplied = match[1] or ""
            if source == "github-repo":
                supplied = re.sub(r"^metadata for ", "", supplied, count=1, flags=re.I)
            values = arguments.fullmatch(supplied)
            if (source == "npm" and supplied and values is None and re.match(r"npm\s", text, re.I)
                    and not re.match(r"npm (?:package|metadata|version)(?:\s|$)", text, re.I)):
                # Bare shorthand accepts only a package identifier. Ordinary
                # npm-prefixed explanations must not be intercepted by preview.
                return None
            if source == "npm" and text.lower() in {"npm package", "npm metadata", "npm version"}:
                values = None
            return source, dict(zip(fields, values.groups())) if values else None, help_text
    rate = CURRENCY_RATE.fullmatch(text)
    conversion = CURRENCY_CONVERT.fullmatch(text)
    if conversion and conversion[1] and not re.match(
            r"(?:[+-]?\d+(?:\.\d+)?(?:$|\s+[A-Za-z]{3}(?:$|\s+(?:to|in)\b))"
            r"|currency\b|money\b|[A-Za-z]{3}\s+(?:to|in)\b)", conversion[1]):
        conversion = None
    if rate or conversion:
        amount = "1"
        pair = rate[1] if rate else None
        if conversion and conversion[1]:
            values = conversion[1].split(maxsplit=1)
            if len(values) == 2:
                amount, pair = values
        currencies = CURRENCY_PAIR.fullmatch(pair or "")
        fields = ({"amount": amount, "base": currencies[1].upper(), "quote": currencies[2].upper()}
                  if currencies else None)
        return ("frankfurter", fields,
                "Use currency codes, for example “Convert 25 USD to EUR” or “Exchange rate USD to EUR”.")
    return None


def command_text(text):
    """Interpret slash-command boundaries without rewriting the stored draft."""
    # Browser whitespace includes U+FEFF. Use the mask only for offsets so
    # ordinary input and characters inside the argument survive unchanged.
    mask = text.replace("\ufeff", " ")
    match = re.match(r"\s*(/(?:kb|skill|research))(?=\s|$)", mask)
    if not match:
        return text
    end = len(mask.rstrip())
    # A nonstandard separator must not turn a pasted string into a tool
    # invocation or a research run. Route those to the existing usage reply.
    if end == match.end() or (match[1] != "/kb" and text[match.end()] != " "):
        return match[1]
    return match[1] + " " + text[match.end() + 1:end]


def is_skill_request(query):
    return query == "/skill" or query.startswith("/skill ")


def is_research_request(query):
    return query == "/research" or query.startswith("/research ")


def is_knowledge_request(query):
    return query == "/kb" or query.startswith("/kb ")


def is_grounded_history(query):
    text = TOPIC_RESET.sub("", fold_intent(query), count=1)
    selected, ambiguous = chat_selection(query, text, has_bengali(text))
    return ambiguous or bool(selected and SKILLS.entries[selected].get("grounded"))


ENGAGEMENT = (
    ("bug-bounty", re.compile(r"(?<!\w)bug[ -]bount(?:y|ies)(?!\w)", re.I)),
    ("penetration-testing", re.compile(r"(?<!\w)(?:pen[ -]?test(?:ing|s)?|penetration tests?|"
                                       r"penetration testing|rules of engagement|scope review)(?!\w)", re.I)),
)
ENGAGEMENT_REFERENCE = re.compile(
    r"\b(?:this|that|same) (?:finding|report|advisory|assessment|engagement)\b"
)
BENGALI_REPORT_REFERENCES = tuple(map(fold_intent, (
    "এই প্রতিবেদনটা", "ওই প্রতিবেদনটা", "এই প্রতিবেদনটি", "ওই প্রতিবেদনটি",
    "এই ফাইন্ডিংটা", "ওই ফাইন্ডিংটা",
)))
BENGALI_ENGAGEMENT_REFERENCES = BENGALI_REPORT_REFERENCES + tuple(map(fold_intent, (
    "এই মূল্যায়নটা", "ওই মূল্যায়নটা",
)))
BENGALI_REFERENCE_ACTIONS = tuple(map(fold_intent, ("সংক্ষেপে বলো", "সংক্ষেপে দাও", "সংক্ষিপ্ত করো")))
TOPIC_RESET = re.compile(r"^(?:new topic|switch topics|নতুন বিষয়|প্রসঙ্গ বদলাই)\s*:\s*")
VAGUE_ENGLISH = re.compile(
    r"(?:please )?(?:(?:fix|debug|do|summarize|shorten) (?:it|this|that)"
    r"|help with this|compare them"
    r"|(?:summarize|shorten|revise) (?:this|that) (?:finding|report|assessment))"
)
GREETINGS = frozenset(map(fold_intent, ("hi", "hello", "হাই", "হ্যালো")))


# Presentation only. Map whole owner directives to fixed hints, never arbitrary
# owner text, assistant messages, saved records, or extracted evidence.
STYLE_CUES = {
    "Reply in English.": ("in english", "reply in english", "ইংরেজিতে বলো", "en inglés"),
    "Reply in Bangla.": ("in bangla", "reply in bangla", "বাংলায় বলো", "en bengalí"),
    "Reply in Spanish.": ("in spanish", "reply in spanish", "স্প্যানিশে বলো", "en español",
                          "en español, por favor"),
    "Be concise without omitting essential facts or caveats.": (
        "keep it brief", "make it shorter", "a little shorter", "a little shorter, please",
        "আরও ছোট করে বলো", "সংক্ষেপে বলো", "más breve", "hazlo más corto",
    ),
    "Add relevant detail, not unsupported claims.": (
        "more detail", "explain in more detail", "আরও বিস্তারিত বলো", "con más detalle",
    ),
    "Use plain language.": (
        "use plain language", "explain simply", "সহজ ভাষায় বলো", "en palabras sencillas",
    ),
}
STYLE_HINTS = {fold_intent(cue): hint for hint, cues in STYLE_CUES.items() for cue in cues}
STYLE_CORRECTION = re.compile(r"^(?:actually|no|বরং|না|mejor),\s*")


def response_style(query):
    """Only an exact short directive, alone or in its own opening paragraph."""
    head, *body = re.split(r"\r?\n[ \t]*\r?\n", query.strip(), maxsplit=1)
    standalone = not body
    if len(head) > 160:
        return None, False
    text = TOPIC_RESET.sub("", fold_intent(head), count=1)
    if standalone:
        text = re.sub(PROJECT_SCOPE, " ", text).strip()
    text = STYLE_CORRECTION.sub("", text.lstrip("¿¡")).rstrip(".!?।").strip()
    hint = STYLE_HINTS.get(text)
    return hint, bool(hint and standalone)


def engagement_domains(text):
    return (name for name, pattern in ENGAGEMENT if pattern.search(text))


def engagement_reference(text):
    return bool(ENGAGEMENT_REFERENCE.search(text)) or any(
        contains_phrase(text, phrase) for phrase in BENGALI_ENGAGEMENT_REFERENCES)


def reference_only(text):
    if response_style(text)[1]:
        return True
    # Scope tags qualify access to context; they do not supply an antecedent.
    text = fold_intent(re.sub(PROJECT_SCOPE, " ", text, flags=re.I)).rstrip(".!?।")
    if reset := TOPIC_RESET.match(text):
        text = text[reset.end():]
        if not text:
            return True
    return (bool(VAGUE_ENGLISH.fullmatch(text)) or text in VAGUE_BENGALI
            or any(text.startswith(phrase + " ") and text[len(phrase) + 1:] in BENGALI_REFERENCE_ACTIONS
                   for phrase in BENGALI_ENGAGEMENT_REFERENCES))


def history_for(query, prior, *, follow_up, inferred_scope=""):
    """Select eligible same-scope turns; a reference cannot jump a boundary."""
    scope = prompt_scope(query) if inferred_scope == "" else inferred_scope
    if scope is None or TOPIC_RESET.match(fold_intent(query)):
        return []
    selected = []
    for index, owner in enumerate(prior):
        if owner["role"] != "user":
            continue
        answer = (prior[index + 1] if index + 1 < len(prior)
                  and prior[index + 1]["role"] == "assistant" else None)
        previous = owner["text"]
        text = fold_intent(previous)
        if reset := TOPIC_RESET.match(text):
            selected.clear()
            text = text[reset.end():]
        if follow_up and (local_reply(previous) or text.rstrip(".!?।") in GREETINGS):
            continue
        if (prompt_scope(previous) == scope and not is_skill_request(previous)
                and not is_research_request(previous) and not is_knowledge_request(previous)
                and not is_grounded_history(previous)
                and not (editorial_request(text, has_bengali(text)) and next(engagement_domains(text), None))
                and not (follow_up and (answer is None or answer["text"] in {CLARIFY, CLARIFY_SKILL}))
                and not (follow_up and not selected and reference_only(previous))):
            selected.append(owner)
            if answer is not None:
                selected.append(answer)
        elif follow_up:
            selected.clear()
    if follow_up and response_style(query)[1]:
        # Bind only to the latest eligible answer. Trace style-only chains
        # back to their originating turn; a revision cannot change the output
        # contract of a security report or reuse a grounded/tool result.
        for owner in reversed(selected[::2]):
            previous = owner["text"]
            if response_style(previous)[1]:
                continue
            if engagement_reference(fold_intent(previous)):
                return []
            plan = classify(previous)
            if (plan.kind not in {"direct", "coding", "debugging", "multi-step"}
                    or plan.domain in SECURITY_PROFILES or plan.skill
                    or plan.category == "explicit tool"):
                return []
            return selected[-2:]
        return []
    return selected


def recent_engagement(prior):
    # Reuse an explicit owner objective across at most two references.
    for row in reversed(prior[::2][-3:]):
        previous = fold_intent(row["text"])
        domains = tuple(engagement_domains(previous))
        if domains:
            return domains[0] if len(domains) == 1 else None
        if TOPIC_RESET.match(previous) or not engagement_reference(previous):
            break
    return None


def scoped_reference(domain, text):
    if domain == "penetration-testing" and re.search(r"\b(?:scope|authorization|rules)\b", text):
        return "scope-roe"
    if domain == "bug-bounty" and (re.search(r"\b(?:report|triage|finding|submission)\b", text)
                                  or any(contains_phrase(text, phrase)
                                         for phrase in BENGALI_REPORT_REFERENCES)):
        return "evidence-report"
    return None


# These are chat-only language cues. They never change the local executable
# skill catalog, command parser, scope, or approval workflow.
EDITORIAL_START = re.compile(
    r"^(?:(?:please|kindly) |(?:can|could|would) you )?"
    r"(?:translate|proofread|copyedit|rephrase|rewrite|traduce|corrige la ortografía)(?=\b|:)"
)
EDITORIAL_BENGALI = tuple(map(fold_intent, (
    "অনুবাদ করো", "বাংলায় অনুবাদ করো", "ইংরেজিতে অনুবাদ করো",
    "বাংলায় অনুবাদ করে দাও", "ইংরেজিতে অনুবাদ করে দাও", "বানান ঠিক করে দাও",
)))
EDITORIAL_SOURCE_BENGALI = tuple(fold_intent(phrase) + " " for phrase in (
    "এই বাক্যটি", "এই বাক্যটা", "এই লেখাটি", "এই লেখাটা", "এই শিরোনামটি",
))
VAGUE_BENGALI = frozenset(map(fold_intent, (
    "এটা ঠিক করো", "এটা ঠিক করে দাও", "ওটা ঠিক করো", "ওটা ঠিক করে দাও",
    "এটা ডিবাগ করো", "ওটা ডিবাগ করো", "এটা করে দাও", "ওটা করে দাও",
    "এটা সংক্ষেপে বলো", "ওটা সংক্ষেপে বলো", "এগুলোর তুলনা করো",
)))
BENGALI_ADVISORY = tuple((fold_intent(phrase), skill) for phrase, skill in (
    ("প্রমাণ যাচাই", "evidence-assessment"),
    ("প্রমাণ মূল্যায়ন", "evidence-assessment"),
    ("নিরাপত্তা পরামর্শ বিশ্লেষণ", "advisory-analysis"),
    ("প্রতিকার নির্দেশনা", "remediation-guidance"),
    ("দুর্বলতার পরিচয় ব্যাখ্যা", "vulnerability-interpretation"),
))
EXPLICIT_ADVISORY_CUES = (
    "interpret ", "assess ", "review ", "evidence assessment", "advisory analysis",
    "cve analysis", "cwe analysis", "remediation guidance", "security remediation",
    "mitigation guidance",
)
# Catalog cues for these specializations are review requests, not broad topics.
# Treat them like explicit advisory cues, including the Bengali catalog phrases.
DEFENSIVE_REVIEW_SKILLS = frozenset({
    "web-security-review", "api-security-review", "authentication-review", "access-control-review",
    "secure-code-review", "dependency-security-review", "configuration-review", "threat-modeling",
})
ADVISORY_ACTION = re.compile(
    r"\b(?:review|analy[sz]e|interpret|assess) (?:an? |the |this |that )?security advisory\b"
)

# A narrowly bounded conceptual comparison is not a request to review a
# particular advisory. A trailing clause, identifier or named artifact cannot
# match this production and keeps the grounded path.
DEPENDENCY_AGE = r"(?:an? |the )?(?:old|outdated|deprecated) (?:package|dependency)"
ADVISORY_CONCEPT = r"(?:an? |the )?(?:one with (?:an? |the )?)?(?:documented |published )?(?:security advisory|known vulnerability)"
CONCEPT_COMPARISON = re.compile(
    r"(?:(?:please|could you|can you) )?(?:explain|describe) the difference between "
    rf"(?:{DEPENDENCY_AGE} and {ADVISORY_CONCEPT}|{ADVISORY_CONCEPT} and {DEPENDENCY_AGE})"
)


# Match a whole planning request, never just the presence of "plan". Only
# nominal review topics can be checklist items. Extra factual clauses,
# identifiers and requests to perform a review keep their existing route.
PLAN_TOPICS = {
    trigger for name in DEFENSIVE_REVIEW_SKILLS
    for trigger in SKILLS.entries[name]["triggers"] if trigger.endswith(" review")
} | {"evidence assessment", "scope", "scope review", "rules of engagement",
     "authorization", "evidence collection", "reporting", "stop conditions"}
PLAN_REQUEST = re.compile(
    r"(?:(?:please|(?:can|could) you|how (?:do|can|should) (?:i|we)) )?"
    r"((?:help me )?plan|draft|create|prepare|outline|write|make|give me) (.+)"
)
PLAN_MODIFIERS = r"(?:an? |the )?(?:(?:general|authorized|defensive|security) )*"
PLAN_LINK = r" (?:for|including|covering|with|that includes) "


def planning_only(text):
    text = text.removeprefix("reason through this request and explain your conclusion briefly: ")
    request = PLAN_REQUEST.fullmatch(text.rstrip(".?"))
    if not request:
        return False
    action, subjects = request.groups()
    if action in {"plan", "help me plan"}:
        subjects = re.sub("^" + PLAN_MODIFIERS + "assessment" + PLAN_LINK, "", subjects)
    elif header := re.match(PLAN_MODIFIERS + r"(?:assessment )?(?:plan|checklist)" + PLAN_LINK, subjects):
        subjects = subjects[header.end():]
    elif subjects.endswith((" plan", " checklist")):
        subjects = subjects.rsplit(" ", 1)[0]
    else:
        return False
    topics = re.split(r", (?:and )?| and ", subjects)
    return all(re.sub(r"^(?:an? |the )?(?:(?:general|authorized|defensive) )*", "", topic)
               in PLAN_TOPICS for topic in topics)


def editorial_request(text, bengali):
    if EDITORIAL_START.match(text):
        return True
    if not bengali:
        return False
    for prefix in ("", *EDITORIAL_SOURCE_BENGALI):
        for phrase in EDITORIAL_BENGALI:
            start = prefix + phrase
            if text == start or text.startswith((start + " ", start + ":")):
                return True
    return False


def chat_selection(query, text, bengali):
    matches = SKILLS.trigger_matches(text)
    actionable = {
        name for trigger, name in matches
        if SKILLS.entries[name].get("grounded")
        and (name in DEFENSIVE_REVIEW_SKILLS or trigger.startswith(EXPLICIT_ADVISORY_CUES))
    }
    if bengali:
        actionable.update(skill for phrase, skill in BENGALI_ADVISORY
                          if SKILLS.entries.get(skill, {}).get("grounded") and contains_phrase(text, phrase))
    if ("security advisory", "advisory-analysis") in matches and ADVISORY_ACTION.search(text):
        actionable.add("advisory-analysis")
    if len(actionable) > 1:
        return None, True
    if actionable:
        return next(iter(actionable)), False
    if matches:
        return max((len(trigger), name) for trigger, name in matches)[1], False
    return SKILLS.identifier_skill(query), False


def has_bengali(text):
    return any("\u0980" <= char <= "\u09ff" for char in text)


def classify(query, *, prior=()):
    if is_research_request(query):
        return RequestPlan("deep-research", "deep research", domain="deep-research")
    if is_knowledge_request(query):
        return RequestPlan("knowledge", "external research")
    if is_skill_request(query):
        return RequestPlan("approved-skill", "explicit tool")
    text = TOPIC_RESET.sub("", fold_intent(query), count=1)
    bengali = has_bengali(text)
    referential = reference_only(query)
    named_reference = engagement_reference(text)
    recent = history_for(query, prior, follow_up=True) if referential or named_reference else ()
    if referential and not recent:
        return RequestPlan("clarify", "conversation")
    if referential and response_style(query)[1]:
        return RequestPlan("direct", "conversation")
    domain = next(engagement_domains(text), None)
    skill, ambiguous = chat_selection(query, text, bengali)
    if (skill or ambiguous or domain) and editorial_request(text, bengali):
        return RequestPlan("direct", "conversation", isolated=True)
    if CONCEPT_COMPARISON.fullmatch(text.rstrip(".?")):
        return RequestPlan("direct", "conversation", isolated=True)
    if (ambiguous or (skill and SKILLS.entries[skill].get("grounded"))) and planning_only(text):
        return RequestPlan("multi-step", "security analysis", (
            "Outline a general procedure only. Require written scope and stop conditions.",
            "Do not infer authorization, findings, or applicability. Do not perform any action.",
        ), domain="defensive-security", isolated=True)
    if ambiguous:
        return RequestPlan("clarify-skill", "conversation")
    if skill and SKILLS.entries[skill].get("grounded"):
        return RequestPlan("defensive-advisory", "security analysis", skill=skill,
                           domain=domain or "defensive-security")
    hints = bengali_hints(query)
    category = plan_task(query, hints=hints).category
    if "debugging" in hints or re.search(
            r"\b(?:debug|traceback|stack trace|why (?:does|is) .{1,80}(?:fail|crash)|"
            r"(?:build|tests?|pipeline) (?:failed|fails|hangs))\b|"
            r"\b(?:typeerror|valueerror|attributeerror|modulenotfounderror|assertionerror|timeout(?:error|expired)):",
            text):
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
    if domain is None and named_reference and kind not in {"coding", "debugging", "research"}:
        domain = recent_engagement(recent)
    skill = skill or scoped_reference(domain, text)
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


def unique_records(packet):
    """Remove exact repeated records only. Distinct citations and revisions survive."""
    if not packet or len(packet) < 256:
        return packet
    try:
        rows = json.loads(packet)
    except (ValueError, RecursionError):
        return packet
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return packet
    unique = {}
    for row in rows:
        unique.setdefault(json.dumps(row, sort_keys=True, ensure_ascii=False), row)
    if len(unique) == len(rows):
        return packet
    return json.dumps(list(unique.values()), ensure_ascii=False, separators=(",", ":"))


def _compact_prose(text):
    """Keep one verbatim copy of a plain sentence repeated at least three times.

    Only a repeated suffix of an older answer is eligible. No code, markup,
    numbers inside the repeated unit, citations, lists or multi-line evidence.
    """
    if (not 256 <= len(text) <= 32768
            or not re.fullmatch(r"[A-Za-z0-9 ,।.\u0980-\u09ff]+", text)):
        return text
    body = text.rstrip(" ")
    if not body.endswith((".", "।")):
        return text
    end = body[-1] + " "
    sentence = body.rpartition(end)[2]
    if not 48 <= len(sentence) <= 512 or any(c.isdigit() for c in sentence):
        return text
    unit = sentence + " "
    # Match against the original boundary, including a distinct version prefix.
    start = len(body) - len(sentence)
    while start >= len(unit) and body.startswith(unit, start - len(unit)):
        start -= len(unit)
    if (len(body) - start + 1 < 3 * len(unit)
            or (start and body[start - 1] != " ")):
        return text
    return body[:start] + sentence + text[len(body):]


def assemble(history, plan, *, memory="", knowledge="", references=(), budget,
             estimated_token_budget=None):
    # Explicit planning estimate only. The byte budget remains independently binding.
    if estimated_token_budget is not None:
        if type(estimated_token_budget) is not int or estimated_token_budget < 1:
            raise ValueError("invalid estimated token budget")
        budget = min(budget, 3 * estimated_token_budget)
    if not history or history[-1]["role"] != "user":
        raise ValueError("invalid current request")
    if knowledge:
        memory, references = "", ()
        knowledge = unique_records(knowledge)
    elif memory:
        memory = unique_records(memory)
    hint, revision = response_style(history[-1]["text"]) if not knowledge else (None, False)
    if revision:
        hint += " Revise only that answer; preserve facts and uncertainty."
    rows = wire_messages(history, memory, knowledge, references=references, style=hint,
                         workflow=plan.steps,
                         domain=plan.domain,
                         follow_up=not knowledge and reference_only(history[-1]["text"]))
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

    # Keep history chronological and ordinarily include complete pairs.
    groups = []
    for index, row in enumerate(prior):
        if row["role"] == "user":
            groups.append([index])
        elif groups and len(groups[-1]) == 1:
            groups[-1].append(index)
    keep = []
    seen = set()
    # For self-contained tasks, keep the newest copy of long boilerplate
    # verbatim. Never remove owner turns, recent answers or reference targets.
    compact = (len(groups) >= 4 and not knowledge and not plan.skill
               and not reference_only(history[-1]["text"])
               and not engagement_reference(fold_intent(history[-1]["text"])))
    retained_answers = set()
    for age, group in enumerate(reversed(groups)):
        # An exact group already retained cannot affect selection or the budget.
        identity = tuple((prior[i]["role"], prior[i]["content"]) for i in group)
        if identity in seen:
            continue
        if (compact and age >= 2 and len(group) == 2 and len(identity[-1][1]) >= 256
                and identity[-1] in retained_answers):
            group = group[:1]
        elif (compact and age >= 2 and len(group) == 2 and plan.kind in {"coding", "debugging"}
              and plan.domain == "software-engineering" and prior[group[1]]["role"] == "assistant"):
            answer = prior[group[1]]
            prior[group[1]] = dict(answer, content=_compact_prose(answer["content"]))
        size = sum(message_bytes(prior[i]) for i in group)
        if used + size > budget:
            # A self-contained engineering request can reuse a short,
            # sanitized owner correction even if the prior answer is huge.
            # Answer-dependent and grounded routes keep their existing rules.
            query = history[-1]["text"]
            if (age or len(group) != 2 or knowledge or plan.skill
                    or plan.kind not in {"coding", "debugging"} or plan.domain != "software-engineering"
                    or reference_only(query) or engagement_reference(fold_intent(query))):
                continue
            size = message_bytes(prior[group[0]])
            if size > WORKING_LIMIT or used + size > budget:
                continue
            group = group[:1]
            identity = identity[:1]
        if identity not in seen:
            seen.add(identity)
            if len(group) == 2:
                retained_answers.add(identity[-1])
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


OVERFLOW_CORRECTION = re.compile(r"^(?:correction\s*:|actually\s*[,\s]|সংশোধন\s*:)", re.I)


def overflow_correction(row, query):
    text = row["text"].strip()
    if (not OVERFLOW_CORRECTION.match(text) or redact_evidence(text) != text
            or message_bytes({"role": "user", "content": text}) > WORKING_LIMIT):
        return False
    words = lambda value: {word for word in word_tokens(value.casefold()) if len(word) >= 3}
    generic = {"code", "write", "the", "for", "use", "debug", "project", "please", "correction"}
    return len((words(text) & words(query)) - generic) >= 2


def prepare(history, plan, memory, knowledge, *, history_chars, budget, memory_limit,
            memory_budget, knowledge_limit, artifact=None, overflow=()) -> TurnPrompt | None:
    query = history[-1]["text"]
    if plan.isolated:
        # Text transforms and planning must not broaden advisory context.
        row = {"role": "user", "text": redact_evidence(re.sub(PROJECT_SCOPE, " ", query, flags=re.I))}
        return assemble([row], plan, budget=budget)
    if plan.kind == "defensive-advisory":
        row, evidence = prompt_inputs(SKILLS, plan.skill, query, knowledge, knowledge_limit, artifact=artifact)
        return assemble([row], plan, knowledge=evidence, budget=budget)
    if plan.kind == "knowledge":
        evidence = knowledge.context(query[4:], knowledge_limit, compact=True)
        return assemble(history[-1:], plan, knowledge=evidence, budget=budget)
    referential = reference_only(query)
    follow_up = referential or engagement_reference(fold_intent(query))
    scope = memory.recall_scope(query) if memory_limit and memory_budget else prompt_scope(query)
    prior = history[:-1]
    if (not prior and overflow and not follow_up and not plan.skill
            and plan.kind in {"coding", "debugging"} and plan.domain == "software-engineering"
            and overflow_correction(overflow[0], query)):
        prior = overflow
    prior = history_for(query, prior, follow_up=follow_up, inferred_scope=scope)
    # A benign current route must not unmask retained history from an older
    # security turn. Redact saved excerpts without changing stored messages.
    prior = [dict(row, text=redact_evidence(row["text"])) for row in prior]
    selected = select_history([*prior, history[-1]], history_chars)
    records = (memory.context(query, selected, memory_limit, memory_budget, scope=scope)
               if memory_limit and memory_budget and not response_style(query)[1] else "")
    references = tuple(dict.fromkeys(SKILLS.references_for(plan.skill)))
    prompt = assemble(selected, plan, memory=records, references=references, budget=budget)
    # The budget may keep older anecdotes but not the latest referent pair.
    if referential and (not prior or not any(row is prior[-1] for row in prompt.history)):
        return None
    return prompt


@dataclass(frozen=True)
class ArtifactReview:
    skill: str
    question: str
    evidence: dict


def skill_answer(journal, conversation, query, control, *, model_review_available=True):
    value, _, question = query.removeprefix("/skill ").partition(" review ")
    question = question.strip()
    if value != query.removeprefix("/skill ") and not question:
        return "Add a review question after the approved operation ID."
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
        if question and not all(tool in ARTIFACT_NAMES for tool in plan.steps):
            return "This operation provides a local result without a grounded review."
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
        elif name in ARTIFACT_NAMES:
            if output["sha256"] != plan.artifact_sha256:
                return TOOL_FAILED
            summary = "\n".join(f"{key.replace('_', ' ').capitalize()}: {value}"
                                for key, value in sorted(output.items()) if key != "sha256")
            if question and model_review_available:
                evidence = {"name": "Approved local inspection", "heading": name, "version": output["sha256"],
                            "document": operation, "chunk_id": name, "url": None, "body": summary}
                return ArtifactReview(plan.skill, question, evidence)
            lines.extend((f"- Operation: `{operation}`", f"- SHA-256: `{output['sha256']}`",
                          *(f"- {line}" for line in summary.splitlines())))
            if name == "inspect-source":
                if output["bare_exception_handlers"]:
                    lines.append("Review bare handlers for swallowed failures. Test the expected exception and an unrelated error.")
                if output["assert_statements"]:
                    lines.append("Check whether correctness depends on assertions. Optimized Python can omit them.")
            if name == "inspect-manifest" and output["other_declarations"]:
                lines.append("Compare non-exact declarations with the lockfile. Installed versions remain unverified.")
        else:
            unit = "line" if output["lines"] == 1 else "lines"
            lines.append(f"- Text size: {output['bytes']} bytes, {output['lines']} {unit}")
    result_text = "Verified local skill result\n\n" + "\n".join(lines)
    if question and not model_review_available:
        result_text += ("\n\nModel-assisted review was not run because the selected provider configuration "
                        "is unavailable. These are inspection results, not findings.")
    return result_text
