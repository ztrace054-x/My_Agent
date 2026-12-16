"""Bounded local concept matching and injectable embedding scoring."""
import json
import math
import os
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Protocol

from .tokenizer import word_tokens

SOURCE_PREFIX = 1
SOURCE_SUFFIX = 2


CONCEPTS = {
    "recovery": ("disaster recovery", "recovering", "recovery", "restore", "restoration"),
    "rate_limit": ("rate limit", "rate limits", "throttling", "throttle", "request quota"),
    "sign_in": ("sign in", "sign-in", "log in", "login", "authenticate", "authentication"),
    "concise": ("concise", "brief", "succinct", "short"),
    "bullets": ("bullet points", "bulleted list", "unordered list"),
    "retention": ("retention", "keep history", "storage duration"),
    "pagination": ("pagination", "page navigation", "paging", "page through"),
    "expiration": ("expire", "expires", "expiration", "expiry", "validity period"),
}
PATTERNS = {key: re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, values)) + r")(?!\w)")
            for key, values in CONCEPTS.items()}
CANDIDATES = 256


class Embedder(Protocol):
    def embed(self, text: str) -> Mapping[str, float] | Sequence[float]: ...


class LocalConcepts:
    def embed(self, text):
        text = text.casefold()
        concepts = {}
        for key, pattern in PATTERNS.items():
            if pattern.search(text):
                concepts["concept:" + key] = 1.0
                text = pattern.sub(" ", text)
        if not concepts:
            return {}
        filler = set("what is are how to the a an do i does can could it with for my please use prefer replies reply explain".split())
        concepts.update({"word:" + term: 0.8 for term in set(word_tokens(text)) - filler})
        return concepts


def configured():
    mode = os.getenv("SORA_SEMANTIC_MODE", "local")
    threshold = float(os.getenv("SORA_SEMANTIC_MIN", "0.75"))
    rerank = os.getenv("SORA_KNOWLEDGE_RERANK", "0")
    if mode not in {"local", "off"} or not 0 < threshold <= 1 or rerank not in {"0", "1"}:
        raise ValueError("Invalid retrieval configuration")
    return (LocalConcepts() if mode == "local" else None), threshold, rerank == "1"


def vector(value):
    if len(value) > 4096:
        raise ValueError("Embedding is too large")
    entries = value if isinstance(value, Mapping) else dict(enumerate(value))
    result = {key: float(item) for key, item in entries.items()}
    norm = math.hypot(*result.values())
    if not math.isfinite(norm):
        raise ValueError("Invalid embedding")
    return {key: item / norm for key, item in result.items()} if norm else {}


def semantic_scores(embedder, query, candidates, content, minimum):
    if embedder is None:
        return {}
    try:
        needle = vector(embedder.embed(query))
        if not needle:
            return {}
        scored = {}
        for row in candidates:
            candidate = vector(embedder.embed(content(row)))
            score = math.fsum(value * candidate.get(key, 0) for key, value in needle.items())
            if score >= minimum - 1e-12:
                scored[row["id"]] = min(score, 1.0)
        return scored
    except Exception:
        # Optional embedding adapters cannot make lexical retrieval unavailable.
        return {}


def fused_ranks(lexical, semantic):
    """Combine bounded ranks. Exact matches carry more weight than concepts."""
    fused = {}
    ranked = sorted(semantic, key=semantic.get, reverse=True)
    for ordering, weight in ((lexical, 2), (ranked, 1)):
        for rank, ident in enumerate(ordering, 1):
            fused[ident] = fused.get(ident, 0) + weight / (20 + rank)
    return fused



def compact_span(tokens, terms):
    """Width of the shortest unordered window covering all distinct terms."""
    last = {}
    best = math.inf
    needed = len(terms)
    for index, term in enumerate(tokens):
        if term not in terms:
            continue
        last[term] = index
        if len(last) == needed:
            best = min(best, index - min(last.values()) + 1)
            if best == needed:
                break
    return best


def json_bytes(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def excerpt(text, query_terms, byte_limit, *, prefer_complete=False):
    """Return a query-ranked contiguous span, with original character offsets."""
    if len(text.encode("utf-8")) <= byte_limit:
        return text, 0, len(text)
    starts = [match.start() for match in re.finditer(r"(?<!\S)\S", text)]
    best, best_rank = ("", 0, 0), (-1, False, 0)
    next_start = 0
    for start in starts:
        if start < next_start:
            continue
        next_start = start + max(1, byte_limit // 8)
        window = text[start:start + byte_limit + 1]
        available = window.encode("utf-8")[:byte_limit].decode("utf-8", errors="ignore")
        if start + len(available) < len(text) and not text[start + len(available)].isspace():
            boundary = list(re.finditer(r"\s+", available))
            available = available[:boundary[-1].start()] if boundary else ""
        available = available.rstrip()
        if not available:
            continue
        # A window ending on the query alone can lose the value just after it.
        complete = start + len(available) == len(text) or available.endswith((".", "!", "?", "।"))
        score = (len(set(word_tokens(available.casefold())) & query_terms),
                 prefer_complete and complete, len(available))
        if score > best_rank:
            best, best_rank = (available, start, start + len(available)), score
    return best


def evidence_window(row, terms, byte_limit, *, prefer_complete=False):
    """For mapped code prefer complete available lines without losing query hits."""
    text = row["body"]
    fallback = excerpt(text, terms, byte_limit, prefer_complete=prefer_complete)
    if "source_line_start" not in row or len(text.encode("utf-8")) <= byte_limit:
        return fallback
    needed = terms & set(word_tokens(fallback[0].casefold()))
    boundaries = [0, *(match.end() for match in re.finditer(r"\n", text))]
    if boundaries[-1] != len(text):
        boundaries.append(len(text))
    byte_offsets, hits_by_line, nonblank = [0], [], []
    for start, end in zip(boundaries, boundaries[1:]):
        line = text[start:end]
        byte_offsets.append(byte_offsets[-1] + len(line.encode("utf-8")))
        hits_by_line.append(terms & set(word_tokens(line.casefold())))
        nonblank.append(bool(line.strip()))
    best, rank = fallback, (-1, -1)
    stop, content = 0, 0
    hits = Counter()
    for i, start in enumerate(boundaries[:-1]):
        if stop < i:
            stop = i
        high = byte_offsets[i] + byte_limit
        while stop + 1 < len(boundaries) and byte_offsets[stop + 1] <= high:
            hits.update(hits_by_line[stop])
            content += nonblank[stop]
            stop += 1
        end = boundaries[stop]
        score = (len(hits), end - start)
        if content and needed <= hits.keys() and score > rank:
            best, rank = (text[start:end], start, end), score
        if i < stop:
            for term in hits_by_line[i]:
                hits[term] -= 1
                if not hits[term]:
                    del hits[term]
            content -= nonblank[i]
    return best


def slice_evidence(row, start, end):
    """Advance chunk-relative offsets and original code lines together."""
    text = row["body"]
    offset = row.get("excerpt_start", 0)
    sliced = row | dict(body=text[start:end], excerpt_start=offset + start, excerpt_end=offset + end)
    if "source_line_start" in row:
        sliced["source_line_start"] += text.count("\n", 0, start)
    if "source_line_edges" in row:
        edges = row["source_line_edges"]
        # A nested slice can discard a clipped edge or create a new one.
        prefix = bool(edges & SOURCE_PREFIX) if start == 0 else text[start - 1] != "\n"
        suffix = bool(edges & SOURCE_SUFFIX) if end == len(text) else (
            end == 0 or (text[end - 1] != "\n" and text[end] != "\n"))
        sliced["source_line_edges"] = SOURCE_PREFIX * prefix | SOURCE_SUFFIX * suffix
    return sliced


PARAGRAPH_BREAK = re.compile(r"\n(?:[ \t]*\n)+")
# Deliberately narrow literal markers, not an inference about applicability.
APPLICABILITY = re.compile(
    r"(?im)^[ \t]*(?:applicability[ \t]*:|applies[ \t]+only\b|"
    r"not[ \t]+applicable\b|only[ \t]+(?:for|on|when)\b)"
)


def paragraph_spans(text):
    breaks = list(PARAGRAPH_BREAK.finditer(text))
    return tuple(zip([0, *(match.end() for match in breaks)],
                     [*(match.start() for match in breaks), len(text)]))


def applicability_spans(text):
    return tuple((start, end) for start, end in paragraph_spans(text)
                 if APPLICABILITY.search(text, start, end))


def preserves_applicability(text, start, end):
    return all(start <= left and right <= end for left, right in applicability_spans(text))



def compact_evidence(row, terms):
    """Trim remote unmatched paragraphs only around a complete literal anchor."""
    body = row["body"]
    if len(terms) < 3 or "\n" not in body:
        return row
    spans = paragraph_spans(body)
    if len(spans) < 3:
        return row
    protected, qualified = [], []
    anchor = False
    for index, (start, end) in enumerate(spans):
        paragraph = body[start:end]
        matched = terms.intersection(word_tokens(paragraph.casefold()))
        anchor |= matched == terms
        if matched or any(char.isdecimal() for char in paragraph):
            protected.append(index)
        if APPLICABILITY.search(paragraph):
            qualified.append(index)
    if not anchor:
        return row
    # Keep the previous query/numeric neighborhood and any explicit
    # applicability paragraphs, without retaining neighbors of those notices.
    first = min([max(0, protected[0] - 1), *qualified])
    last = max([min(len(spans) - 1, protected[-1] + 1), *qualified])
    start, end = spans[first][0], spans[last][1]
    if start == 0 and end == len(body):
        return row
    candidate = slice_evidence(row, start, end)
    return candidate if json_bytes(candidate) < json_bytes(row) else row


def fit_excerpt(row, terms, room, *, preserve_applicability=False):
    """Keep a literal window only if its provenance, query hits and numbers fit."""
    text = row["body"]
    hits = terms.intersection(word_tokens(text.casefold()))
    if not hits:
        return
    end = len(text)
    # Bound metadata first, then account for JSON escaping in the actual span.
    width = room - json_bytes(slice_evidence(row, end, end))
    while width > 0:
        body, start, stop = evidence_window(row, hits, width, prefer_complete=True)
        if not body or not hits.issubset(word_tokens(body.casefold())):
            return
        if any(c.isdecimal() for c in text[:start] + text[stop:]):
            return
        if preserve_applicability and not preserves_applicability(text, start, stop):
            return
        candidate = slice_evidence(row, start, stop)
        excess = json_bytes(candidate) - room
        if excess <= 0:
            return candidate
        width = min(width - 1, len(body.encode()) - excess)


def pack_evidence(candidates, limit, budget, *, terms=None, preserve_applicability=False):
    """Reserve every fitting row before spending spare bytes on excerpts."""
    rows, seen, deferred = [], set(), []
    if limit <= 0:
        return rows
    for row in candidates:
        identity = (row["document"], row.get("heading"), row["body"])
        if identity in seen:
            continue
        candidate = rows + [row | {"citation": f"K{len(rows) + 1}"}]
        if json_bytes(candidate) > budget:
            if terms:
                deferred.append(row)
            continue
        rows = candidate
        seen.add(identity)
        if len(rows) == limit:
            return rows
    for row in deferred:
        identity = (row["document"], row.get("heading"), row["body"])
        if identity in seen:
            continue
        room = budget - json_bytes(rows) - (2 if rows else 0)
        short = fit_excerpt(row | {"citation": f"K{len(rows) + 1}"}, terms, room,
                            preserve_applicability=preserve_applicability)
        if short:
            rows.append(short)
            seen.add(identity)
            if len(rows) == limit:
                break
    return rows
