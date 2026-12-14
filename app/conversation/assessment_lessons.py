"""Rank private, owner-authored lessons without loading any instructions."""
from app.security.redaction import redact_evidence

from .memory import validate_text, words


RECORD_KIND = "assessment_lesson"
CANDIDATE_LIMIT = 32
RESULT_LIMIT = 3
BYTE_BUDGET = 2600


def retained_text(value):
    text = validate_text(value)
    if text != redact_evidence(text) or not words(text):
        raise ValueError("Invalid lesson text")
    return text


def rank(query, focus, rows):
    terms = words(query)
    if not terms:
        return []
    ranked = []
    for row in rows:
        data = row["data"]
        overlap = len(terms & words(data["title"] + " " + data["guidance"]))
        if overlap >= min(2, len(terms)):
            ranked.append((data["skill"] == focus, overlap, row["seq"], row))
    ranked.sort(key=lambda item: item[:3], reverse=True)
    return [row for *_, row in ranked]


def workflow(text):
    """Recognize only the reviewed draft format with an explicit passing check."""
    parts = text.split(" · ")
    labels = ("Cause — ", "Correction — ", "Passed — ", "Scope — ")
    if len(parts) == 4 and all(part.startswith(label) and part[len(label):].strip()
                               for part, label in zip(parts, labels)):
        return parts[3], parts[1], parts[2]
    return None


def proposal(sources):
    """Pair current lessons backed by disjoint evidence. Return advisory text only."""
    for i, (first, steps, evidence) in enumerate(sources):
        for second, other_steps, other in sources[i+1:]:
            if (first["skill"] == second["skill"] and first["finding"] != second["finding"]
                    and steps == other_steps and evidence.isdisjoint(other)):
                return {"title": first["title"], "steps": list(steps),
                        "lessons": [first["id"], second["id"]]}
    return None


def excerpt(row):
    data = row["data"]
    return {
        "id": row["id"], "finding": row["parent"], "approved_at": row["created"],
        **{key: data[key] for key in ("title", "guidance", "skill", "skill_version", "version", "expires",
                                     "review", "snapshot", "authorization", "restored_from")},
    }
