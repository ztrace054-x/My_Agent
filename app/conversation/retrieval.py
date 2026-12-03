"""Bounded local concept matching and injectable embedding scoring."""
import math
import os
import re
from collections.abc import Mapping, Sequence
from typing import Protocol

from .tokenizer import word_tokens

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
