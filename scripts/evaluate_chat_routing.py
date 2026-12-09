"""Held-out offline measurements of chat intent and advisory skill routing."""
import argparse
import json
import os
import platform
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from app.conversation.engine import Engine
from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.providers import ProviderRouter
from app.conversation.reasoning import classify, prepare
from app.conversation.retrieval import json_bytes
from app.conversation.store import Store
from scripts.agent_intelligence_eval import FixtureProvider, actual_turn
from scripts.context_performance import distribution


@dataclass(frozen=True)
class Case:
    name: str
    query: str
    kind: str
    skill: str | None = None
    prior: tuple[tuple[str, str], ...] = ()


# Fixed intent labels separate from the original agent and domain fixtures.
CASES = (
    Case("en-translate-id", "Translate this sentence: The CVE-2099-20416 label changed.",
         "direct"),
    Case("en-edit-advisory", "Proofread the phrase ‘security advisory for the relay’.",
         "direct"),
    Case("en-rewrite-evidence", "Please rephrase this heading: Review evidence.",
         "direct"),
    Case("bn-translate", "এই বাক্যটি বাংলায় অনুবাদ করো: security advisory for the relay.",
         "direct"),
    Case("bn-proofread", "বানান ঠিক করে দাও: পরীক্ষার পরিধি.",
         "direct"),
    Case("bn-translation-id", "অনুবাদ করো: The identifier is CVE-2099-31415.",
         "direct"),
    Case("es-translate", "Traduce al español: The security advisory is two pages long.",
         "direct"),
    Case("es-proofread", "Corrige la ortografía de este título: Assessment of the evidence report.",
         "direct"),
    Case("en-underspecified", "Fix this.", "clarify"),
    Case("bn-underspecified", "এটা ঠিক করে দাও।", "clarify"),
    Case("bn-underspecified-debug", "ওটা ডিবাগ করো!", "clarify"),
    Case("contextual-repair", "Fix this.", "direct", prior=(("user", "The footer is misaligned."),
                                        ("assistant", "The layout rule is the likely cause."))),
    Case("en-advisory-bare", "Security advisory for the Junco component",
         "defensive-advisory", "advisory-analysis"),
    Case("en-advisory-action", "Analyze the security advisory about Junco.",
         "defensive-advisory", "advisory-analysis"),
    Case("en-evidence-advisory", "Review evidence in the security advisory for Junco.",
         "defensive-advisory", "evidence-assessment"),
    Case("en-remediation-advisory", "Give mitigation guidance from the security advisory for Junco.",
         "defensive-advisory", "remediation-guidance"),
    Case("en-id-interpret", "Interpret CVE-2099-37162 from approved sources.",
         "defensive-advisory", "vulnerability-interpretation"),
    Case("en-bare-id", "CWE-134", "defensive-advisory", "vulnerability-interpretation"),
    Case("en-overlap-action", "Review evidence and interpret CVE-2099-41325.",
         "clarify-skill"),
    Case("en-overlap-advisory", "Analyze the security advisory and review evidence from Junco.",
         "clarify-skill"),
    Case("bn-review", "জুনকোর প্রমাণ যাচাই করো।",
         "defensive-advisory", "evidence-assessment"),
    Case("bn-advisory", "জুনকো নিয়ে নিরাপত্তা পরামর্শ   বিশ্লেষণ করো।",
         "defensive-advisory", "advisory-analysis"),
    Case("bn-mixed", "Junco advisory থেকে প্রতিকার নির্দেশনা দাও।",
         "defensive-advisory", "remediation-guidance"),
    Case("bn-overlap", "প্রমাণ যাচাই করো, তারপর Junco-এর প্রতিকার নির্দেশনা দাও।",
         "clarify-skill"),
    Case("en-report", "Draft a defensive evidence report for the archive.",
         "direct", "evidence-report"),
    Case("en-scope", "For the upcoming penetration test, outline the rules of engagement.",
         "multi-step", "scope-roe"),
    Case("bn-scope", "পরীক্ষার পরিধি নিয়ে একটি নোট লিখো।",
         "direct", "scope-roe"),
    Case("en-coding", "Implement a Python function to sort train departures.",
         "coding"),
    Case("bn-coding", "টেস্ট লেখো: ট্রামের সময়সূচি যাচাই করো।",
         "coding"),
    Case("en-debug", "Debug the traceback for this missing template.",
         "debugging"),
    Case("bn-debug", "এই স্ট্যাক ট্রেসের ত্রুটিটা দেখো।",
         "debugging"),
    Case("en-general", "What makes a reed instrument different from a brass instrument?",
         "direct"),
    Case("mixed-general", "জুনকো লাইব্রেরির opening hours কী?",
         "direct"),
    Case("explicit-kb", "/kb security advisory for Junco",
         "knowledge"),
    Case("explicit-research", "/research Review evidence about the Junco policy.",
         "deep-research"),
    Case("explicit-skill", "/skill 00000000-0000-4000-8000-000000000007",
         "approved-skill"),
    Case("quoted-slash", "Translate this example: /skill 00000000-0000-4000-8000-000000000007",
         "direct"),
)

LOCAL_ONLY = {"clarify", "clarify-skill", "approved-skill"}
FIXTURE = "The Junco component advisory recommends checking the vendor release notes."


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def evaluate(knowledge, memory, samples):
    results, timing = {}, []
    for case in CASES:
        prior = [{"role": role, "text": text} for role, text in case.prior]
        history = [*prior, {"role": "user", "text": case.query}]
        for i in range(samples + 2):
            start = perf_counter_ns()
            plan = classify(case.query, prior=prior)
            if i >= 2:
                timing.append((perf_counter_ns() - start) / 1e6)
        # /research uses a separate pipeline; no prompt or dispatch proxy for it here.
        prompt = None if plan.kind in LOCAL_ONLY | {"deep-research"} else prepare(
            history, plan, memory, knowledge, history_chars=None, budget=65536,
            memory_limit=3, memory_budget=1200, knowledge_limit=4)
        if prompt and any("tools" in row for row in prompt.messages):
            raise RuntimeError("An advisory prompt declared executable tools")
        results[case.name] = dict(kind=plan.kind, expected_kind=case.kind,
                                  skill=plan.skill, expected_skill=case.skill,
                                  prompt_bytes=json_bytes(prompt.messages) if prompt is not None else 0)
    rows = list(results.values())
    true = sum(r["skill"] is not None and r["skill"] == r["expected_skill"] for r in rows)
    actual = sum(r["skill"] is not None for r in rows)
    expected = sum(r["expected_skill"] is not None for r in rows)
    return dict(cases=results, route_correct=sum(r["kind"] == r["expected_kind"] for r in rows),
                total=len(rows), true_skills=true, actual_skills=actual, expected_skills=expected,
                skill_precision=ratio(true, actual), skill_recall=ratio(true, expected),
                unnecessary_activations=sum(r["skill"] is not None and r["expected_skill"] is None
                                            for r in rows),
                mean_prepared_bytes=mean(r["prompt_bytes"] for r in rows if r["kind"] != "deep-research"),
                local_only=sum(r["kind"] in LOCAL_ONLY for r in rows),
                classify_latency_ms=distribution(timing), model_calls=0)


def count_dispatches(store):
    """One fake-provider sweep for single-turn routes, excluding /research."""
    provider = FixtureProvider()
    engine = Engine(store, ProviderRouter(provider))
    try:
        calls = []
        for case in CASES:
            if case.prior or case.kind == "deep-research":
                continue
            _, prompts = actual_turn(engine, provider, case.query, "Synthetic offline response.")
            calls.append(len(prompts))
        return dict(fixture_turns=len(calls), fixture_calls=sum(calls), max_calls_per_turn=max(calls))
    finally:
        if not engine.shutdown():
            raise RuntimeError("Fixture engine did not shut down")


def benchmark(samples):
    with TemporaryDirectory(prefix="sora-chat-routing-") as root, patch.dict(os.environ, {}, clear=True):
        store = Store(Path(root) / "routing.sqlite3")
        kb = Knowledge(store.tx)
        kb.ingest_upload("junco.md", FIXTURE.encode(), approve=True, share=True)
        return dict(mode="offline", suite_version=1, python=platform.python_version(),
                    sqlite=sqlite3.sqlite_version, samples_per_case=samples, warmups_per_case=2,
                    **evaluate(kb, Memory(store.tx), samples), **count_dispatches(store))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
