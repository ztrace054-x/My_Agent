"""Validate extractive answers before publishing them to the chat stream."""
import json
import re
import unicodedata
from decimal import Decimal

from . import source_links
from .documents import LINE_MAPPED_CODE
from .retrieval import SOURCE_PREFIX, SOURCE_SUFFIX, applicability_spans

INSUFFICIENT = "The approved knowledge base has insufficient verified evidence to answer this question."
UNRESOLVED_NUMERIC_CONFLICT = (
    "The approved sources give different values for the same measure. "
    "I can’t verify a single value without knowing which source applies."
)
APPLICABILITY_UNVERIFIED = (
    "I can’t verify the applicability of the selected excerpts. "
    "Specify the edition or operating environment, or include the source’s full applicability notice."
)
FORMATTING = str.maketrans({ord(c): None for c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"})


NUMBER = r"\d+(?:\.\d+)?"
SIGNED_VALUE = rf"[+−-]?{NUMBER}"
NUMERIC_FACT = re.compile(
    rf"([A-Za-z][A-Za-z0-9 _-]{{0,80}} (?:is|are|equals)) ({SIGNED_VALUE}) ([A-Za-z%]+)\.?$",
    re.I,
)
NUMERIC_RANGE = rf"{SIGNED_VALUE}%?\s*(?:[-–—]|\bto\b)\s*{SIGNED_VALUE}%?"
# Ranges consume their full span before the scalar branch is considered.
NUMERIC_SPAN = re.compile(rf"(?<!\w)(?:{NUMERIC_RANGE}|[+−-]{NUMBER}%?)(?!\w)", re.I)


def numeric_value(value):
    return Decimal(value.replace("−", "-"))


def contains_excerpt(body, quote, *, whole_ranges=False, whole_code_lines=False, whole_fact_keys=()):
    if not quote:
        return False

    def word_character(char):
        return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")

    start_word = word_character(quote[0])
    end_word = word_character(quote[-1])
    spans = NUMERIC_SPAN.finditer(body) if whole_ranges and any(c.isdecimal() for c in quote) else iter(())
    span = next(spans, None)
    # A bare scalar fragment ("52 crates") omits the subject needed to
    # detect another approved source asserting a different value.
    fact_spans = ()
    if whole_fact_keys and any(c.isdecimal() for c in quote):
        offset, bounds = 0, []
        for part in body.split("\n\n"):
            text = part.strip()
            fact = NUMERIC_FACT.fullmatch(text)
            if (fact and text.endswith(".")
                    and (fact[1].casefold(), fact[3].casefold()) in whole_fact_keys):
                mark = offset + len(part) - len(part.lstrip())
                bounds.append((mark, mark + len(text)))
            offset += len(part) + 2
        fact_spans = tuple(bounds)
    start = body.find(quote)
    while start != -1:
        end = start + len(quote)
        line_aligned = True
        if whole_code_lines:
            # An exact substring can reverse the apparent meaning of code
            # when it omits a visible prefix or suffix on that line.
            newline = body.find("\n", end)
            line_aligned = (start == 0 or body[start - 1] == "\n") and not body[
                end:newline if newline != -1 else len(body)
            ].strip()
        complete_facts = not any(
            left < end and start < right and not (start <= left and right <= end)
            for left, right in fact_spans
        )
        if (line_aligned and complete_facts and (not start_word or start == 0 or not word_character(body[start - 1]))
                and (not end_word or end == len(body) or not word_character(body[end]))):
            # Reject a clipped range endpoint or a quote that drops a sign.
            # A separate intact occurrence can still support this quotation.
            while span and span.end() <= start:
                span = next(spans, None)
            if not span or span.start() >= start:
                while span and span.end() <= end:
                    span = next(spans, None)
                if not span or span.start() >= end:
                    return True
        start = body.find(quote, start + 1)
    return False


def standalone_numeric(source):
    """Read only whole, plain numeric paragraphs in untrimmed local evidence."""
    if source.get("web") or source.get("public_intel") or "excerpt_start" in source:
        return
    for paragraph in source["body"].split("\n\n"):
        paragraph = paragraph.strip()
        fact = NUMERIC_FACT.fullmatch(paragraph)
        if fact and paragraph.endswith("."):
            subject, value, unit = fact.groups()
            yield paragraph, (subject.casefold(), unit.casefold()), numeric_value(value)


def unrepresented_numeric_conflict(sources, quoted):
    facts = [(source["document"], key, value, (cite, paragraph) in quoted)
             for cite, source in sources.items()
             for paragraph, key, value in standalone_numeric(source)]
    selected = [fact for fact in facts if fact[3]]
    represented = {(key, value) for _, key, value, _ in selected}
    return any(
        (key, value) not in represented
        and any(other_doc != doc and other_key == key and other_value != value
                for other_doc, other_key, other_value, _ in selected)
        for doc, key, value, _ in facts)


def conflicting_scalar_keys(sources):
    by_key = {}
    for source in sources.values():
        for _, key, value in standalone_numeric(source):
            by_key.setdefault(key, set()).add((source["document"], value))
    return {key for key, rows in by_key.items()
            if len({doc for doc, _ in rows}) > 1 and len({value for _, value in rows}) > 1}


def knowledge_answer(raw, knowledge):
    """Validate a local /kb answer and abstain on unaddressed numeric conflicts."""
    return evidence_answer(raw, knowledge, check_numeric_conflicts=True)


def evidence_answer(raw, knowledge, *, check_numeric_conflicts=False):
    try:
        result = json.loads(raw)
        passages = result["passages"]
        status = result["status"]
        if status == "insufficient":
            return INSUFFICIENT
        if status not in {"supported", "partial", "conflict"} or not isinstance(passages, list) or not 1 <= len(passages) <= 8:
            return INSUFFICIENT
        sources = {row["citation"]: row for row in json.loads(knowledge)}
        lines = []
        documents = set()
        cites_external = False
        numeric = {}
        quoted = set()
        applicability, selected_excerpts = {}, {}
        conflict_keys = conflicting_scalar_keys(sources) if check_numeric_conflicts else ()
        for item in passages:
            citation = item["citation"]
            source = sources[citation]
            name = source["name"]
            web = source.get("web") is True
            external = web or source.get("public_intel") is True
            is_code = not external and "." + name.rsplit(".", 1)[-1].lower() in LINE_MAPPED_CODE
            quote = item["quote"].strip("\r\n") if is_code else item["quote"].strip()
            if not quote.strip() or not contains_excerpt(
                    source["body"], quote, whole_ranges=True,
                    whole_code_lines=is_code and "source_line_start" in source,
                    whole_fact_keys=conflict_keys if not (external or is_code)
                    and "excerpt_start" not in source else ()):
                return INSUFFICIENT
            cites_external |= external
            conditions = ()
            if check_numeric_conflicts and not external:
                if citation not in applicability:
                    body = source["body"]
                    applicability[citation] = tuple(body[start:end].strip()
                                                    for start, end in applicability_spans(body))
                conditions = applicability[citation]
                selected_excerpts.setdefault(citation, []).append(quote)
            scope_key = tuple(" ".join(value.casefold().split()) for value in conditions)
            document = (web, source["document"])
            documents.add(document)
            fact = NUMERIC_FACT.fullmatch(quote)
            if fact:
                quoted.add((item["citation"], quote))
                subject, value, unit = fact.groups()
                numeric.setdefault((subject.casefold(), unit.casefold(), scope_key), []).append(
                    (document, numeric_value(value)))
            section = f" · {source['heading']}" if source["heading"] else ""
            version = f" · {source['version']}" if source["version"] else ""
            provenance = f"{name}{section}{version} · document {source['document']} · chunk {source['chunk_id']}"
            if source.get("updated"):
                provenance += f" · indexed {source['updated']}"
            if "excerpt_start" in source:
                provenance += f" · characters {source['excerpt_start']}–{source['excerpt_end']}"
            if is_code and "source_line_start" in source:
                start = source["body"].find(quote)
                # A quoted string that occurs twice in the packed span does
                # not identify which occurrence was intended.
                if source["body"].find(quote, start + 1) == -1:
                    first = source["source_line_start"] + source["body"].count("\n", 0, start)
                    last = first + quote.count("\n")
                    provenance += f" · source lines {first}–{last}"
                    edges = source.get("source_line_edges")
                    if edges is None:
                        provenance += " · original line completeness unknown"
                    elif ((edges & SOURCE_PREFIX and start == 0)
                          or (edges & SOURCE_SUFFIX and "\n" not in source["body"][start + len(quote):])):
                        provenance += " · partial original source line at excerpt boundary"
                provenance += f" · SHA-256 {source['source_sha256']}"
            if is_code and source.get("relation") in (
                    source_links.UNRESOLVED, source_links.LOCAL, source_links.SIBLING, source_links.BOUND_SIBLING):
                provenance += " · " + source["relation"]
            if web:
                provenance = name
            if source["url"]:
                provenance += f" · {source['url']}"
            safe_quote = quote.translate(FORMATTING)
            if is_code:
                # The existing renderer inserts fenced content as literal text.
                # Pick a longer delimiter so source text cannot close the block.
                fence = "~" * max(3, 1 + max(map(len, re.findall(r"~+", safe_quote)), default=0))
                rendered = f"{fence}\n{safe_quote}\n{fence}"
            else:
                safe_quote = re.sub(r"\s+", " ", safe_quote)
                if external:
                    safe_quote = safe_quote.replace("`", "`\u200b")
                rendered = f"> {safe_quote}"
            provenance = re.sub(r"\s+", " ", provenance.translate(FORMATTING))
            line = f"{rendered}\n\n[{item['citation']}] {provenance}"
            if line not in lines:
                lines.append(line)
        # Accept a separate literal notice excerpt only from the same citation.
        # Scope text from another document or clipped terms are not equivalent.
        for citation, conditions in applicability.items():
            if any(not any(condition in quote for quote in selected_excerpts[citation])
                   for condition in conditions):
                return APPLICABILITY_UNVERIFIED
        different_conditions = len({tuple(" ".join(value.casefold().split()) for value in conditions)
                                    for conditions in applicability.values() if conditions}) > 1
        numeric_conflict = any(left != right and a != b for facts in numeric.values()
                               for left, a in facts for right, b in facts)
        missing_comparable_scope = any(
            left != right and scoped_value != unscoped_value
            for (subject, unit, scope), facts in numeric.items() if scope
            for left, scoped_value in facts
            for right, unscoped_value in numeric.get((subject, unit, ()), ())
        )
        if status == "conflict" and len(documents) < 2:
            return INSUFFICIENT
        if check_numeric_conflicts and quoted and unrepresented_numeric_conflict(sources, quoted):
            return UNRESOLVED_NUMERIC_CONFLICT
        header = {"supported": "Relevant excerpts from the approved knowledge base.",
                  "partial": "The sources address part of the question. The remaining details lack verified evidence.",
                  "conflict": "The sources report differing information. Verify which source applies before relying on either. Both excerpts are shown below."}[status]
        if cites_external and status == "supported":
            header = "Relevant excerpts from the research sources."
        if different_conditions and not numeric_conflict:
            detail = ("The cited sources state different applicability conditions. "
                      "Verify which condition applies; the excerpts do not establish a single answer.")
            header = f"{header} {detail}" if status == "partial" else detail
        if missing_comparable_scope:
            header += (" The cited sources give different values and one does not state applicability. "
                       "The excerpts do not establish a single answer.")
        if numeric_conflict and status != "conflict":
            header += " The sources report differing information for a matching numerical statement. Verify which source applies."
        if len(documents) > 1:
            header += (" Source independence is not verified; multiple documents may share an origin.")
        return "\n\n".join([header, *lines])
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return INSUFFICIENT
