"""Local planning only. No network, model calls, or changes to saved messages."""
import os
import re
from dataclasses import dataclass

from .tokenizer import word_tokens


@dataclass(frozen=True)
class TaskPlan:
    category: str
    source: str


def plan_task(text, *, hints=None):
    query = text.casefold()
    if hints is None:
        from .task_language import bengali_hints

        hints = bengali_hints(text)
    rules = (
        ("explicit tool", "requested source", r"\b(use|call|run) (the )?(tool|browser|search|calculator)\b"),
        ("external research", "external if necessary", r"\b(search the web|look up|latest|current price|verify online)\b"),
        ("security analysis", "supplied evidence first", r"\b(security|vulnerability|threat model)\b"),
        ("coding", "project-local first", r"\b(debug|code|traceback|unit test|compiler)\b"),
        ("complex reasoning", "conversation first", r"\b(compare|tradeoffs?|trade-offs?|plan|analyze)\b"),
    )
    for category, source, pattern in rules:
        if (category in hints or (category == "coding" and "debugging" in hints)
                or re.search(pattern, query)):
            return TaskPlan(category, source)
    return TaskPlan("conversation", "conversation first")


def context_budget():
    raw = os.getenv("SORA_CONTEXT_CHARS")
    if raw is None:
        return None
    value = int(raw)
    if not 1 <= value <= 48000:
        raise ValueError("SORA_CONTEXT_CHARS must be between 1 and 48000")
    return value


def select_history(history, budget):
    """Retain every user message; only older assistant detail is optional."""
    if budget is None or sum(len(row["text"]) for row in history) <= budget:
        return history
    if not history or history[-1]["role"] != "user":
        return history
    # Always preserve recent turns and historical statements of constraints/decisions.
    decision = re.compile(r"\b(decid\w*|agreed|must|never|require\w*|prefer\w*|chosen|constraint\w*)\b|সিদ্ধান্ত|অবশ্যই", re.I)
    required = {i for i, row in enumerate(history)
                if row["role"] == "user" or i >= len(history)-5 or decision.search(row["text"])}
    remaining = budget - sum(len(history[i]["text"]) for i in required)
    if remaining < 0:
        return history  # Prefer continuity when a smaller window cannot protect required material.
    terms = set(word_tokens(history[-1]["text"].casefold(), keep_underscore=True))
    def rank(i):
        words = set(word_tokens((history[i-1]["text"] + " " + history[i]["text"]).casefold(),
                                keep_underscore=True))
        return len(terms & words), i
    for i in sorted(set(range(len(history))) - required, key=rank, reverse=True):
        size = len(history[i]["text"])
        if size <= remaining:
            required.add(i)
            remaining -= size
    return [row for i, row in enumerate(history) if i in required]


WORKING_LIMIT = 1200
WORKING_ITEMS = 4
OWNER_CONSTRAINT = re.compile(r"\b(?:must|never|require\w*|prefer\w*|constraint\w*)\b|অবশ্যই", re.I)
OWNER_DECISION = re.compile(r"\b(?:decid\w*|agreed|chosen)\b|সিদ্ধান্ত", re.I)


@dataclass(frozen=True)
class WorkingFact:
    kind: str
    text: str
    source: str | int
    timestamp: str | None


def working_facts(query, omitted):
    """Extract complete sentences from omitted owner turns only."""
    from app.security.redaction import redact_evidence
    from .memory import words

    terms = words(query)
    ranked = []
    for index, row in omitted:
        if row["role"] != "user":
            continue
        for sentence in re.split(r"(?<=[.!?।])\s+|\n+", row["text"]):
            sentence = sentence.strip()
            if not 12 <= len(sentence) <= 280 or redact_evidence(sentence) != sentence:
                continue
            overlap = len(words(sentence) & terms)
            if not overlap:
                continue
            kind = ("constraint" if OWNER_CONSTRAINT.search(sentence) else
                    "decision" if OWNER_DECISION.search(sentence) else "detail")
            fact = WorkingFact(kind, sentence, row.get("id", index + 1), row.get("time"))
            ranked.append((kind != "detail", overlap, index, fact))
    ranked.sort(key=lambda item: item[:3], reverse=True)
    seen = set()
    for _, _, _, fact in ranked:
        key = " ".join(fact.text.casefold().split())
        if key not in seen:
            seen.add(key)
            yield fact
