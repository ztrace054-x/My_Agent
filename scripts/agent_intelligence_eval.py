"""Reproducible offline quality and cost checks for the local SORA agent."""
import argparse
import json
import os
import platform
import sqlite3
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch
from uuid import uuid4

from app.conversation.engine import Engine
from app.conversation.evidence import INSUFFICIENT
from app.conversation.providers import ProviderRouter
from app.conversation.reasoning import APPROVAL_REQUIRED, CLARIFY, classify
from app.conversation.retrieval import json_bytes
from app.conversation.store import Problem, Store
from app.conversation.task_planner import TaskPlanner
from app.conversation.tokenizer import word_tokens
from scripts.context_performance import distribution

SUITE_VERSION = 1
WARMUPS = 2
SNAPSHOT = "Orchard snapshot retention is 72 hours."
POLL = "Granite poll interval is 11 seconds."
PRIVATE = "Private orchard snapshot retention is 90 days."
MEMORY = "Juniper cache format is JSON Lines."
PRIVATE_MEMORY = "Juniper cache format is YAML."
OTHER_MEMORY = "Juniper cache format is XML."
OBSERVATION = "Synthetic audit note: the reviewer did not confirm the hypothesis."


def passage(quote, citation="K1"):
    return json.dumps({"status": "supported", "passages": [{"citation": citation, "quote": quote}]})


class FixtureProvider:
    name, model = "Agent evaluation fixture", "offline"
    demo = configured = True
    timeout = 5

    def __init__(self):
        self.reply, self.prompts = "", []

    def stream(self, history, control):
        self.prompts.append(control.prompt)
        if tuple(history) != control.prompt.history:
            raise RuntimeError("Prompt history mismatch")
        yield self.reply


def seed(engine, root):
    for name, body, shared in (
        ("orchard.md", SNAPSHOT, True),
        ("archive.md", "Orchard snapshot schedule is weekly.", True),
        ("granite.md", POLL, True),
        ("private.md", PRIVATE, False),
    ):
        path = root / name
        path.write_text(body, encoding="utf-8")
        engine.knowledge.ingest(path, approve=True, share=shared)
    for project, topic, body, shared in (
        ("", "juniper-cache", MEMORY, True),
        ("", "juniper-private", PRIVATE_MEMORY, False),
        ("fern", "juniper-cache", OTHER_MEMORY, True),
        ("", "willow-note", "Willow prefers plain text meeting notes.", True),
    ):
        engine.memory.save("decision" if project else "personal", project, topic, body, confirmed=True, share=shared)


def actual_turn(engine, provider, query, reply):
    provider.reply = reply
    provider.prompts.clear()
    cid = engine.store.create()["id"]
    mid = engine.submit(cid, str(uuid4()), query)
    with engine.lock:
        active = engine.active.get(mid)
    if active:
        active[1].join(provider.timeout + 2)
    row = engine.store.message(mid)
    if row["state"] != "completed":
        raise RuntimeError(f"Fixture turn failed: {row['state']} ({row['error']})")
    return row["text"], tuple(provider.prompts)


def planner_case(planner, *, automated=False):
    ws = planner.ws
    project = ws.create(dict(kind="pentest", name="Offline fixture"))["id"]
    target = ws.add(project, "target", dict(host="fixture.example"))["id"]
    ws.add(project, "authorization", dict(target=target, written_permission="Synthetic written scope",
           rules_of_engagement="Local document review only", expires="2099-01-01T00:00:00Z",
           operations=["assessment_plan", "evidence_review"], approve=True))
    finding = ws.add(project, "finding", dict(target=target, title="Offline fixture",
                     description="Local document review"))["id"]
    evidence = ws.add(project, "evidence", dict(finding=finding, name="Fixture note", text=OBSERVATION))
    plan = planner.create(project, dict(goal="review_evidence", finding=finding))

    def act(action, **payload):
        return planner.action(project, plan["id"], action, payload)

    def denied(action, code, **payload):
        try:
            act(action, **payload)
        except Problem as exc:
            return exc.code == code
        return False

    gates = [denied("advance", "task_state_conflict", step="inspect_evidence")]
    act("approve", approve=True)
    gates.append(denied("advance", "task_state_conflict", step="synthesize"))
    generation = {}
    if automated:
        paused = act("automate", approve=True, steps=["inspect_evidence"])
        gates.append(paused["state"] == "paused" and paused["checkpoint_reason"] == "owner_review_required")
        generation = {"generation": paused["generation"]}
        act("resume", approve=True, **generation)
    else:
        act("advance", step="inspect_evidence")
    result = act("advance", step="synthesize", **generation)
    ws.add(project, "revocation", dict(target=target, reason="Fixture closed"))
    gates.append(denied("status", "authorization_required"))
    grounded = (result["state"] == "completed" and result["result"]["status"] == "unreviewed"
                and [row["id"] for row in result["result"]["observations"]] == [evidence["id"]])
    return grounded and all(gates), dict(planner_gates_passed=sum(gates), planner_gates_checked=len(gates))


def measure(engine, provider, samples):
    results = {}

    def run(name, category, evaluate):
        counts, detail, times = Counter(), Counter(), []
        for i in range(samples + WARMUPS):
            start = perf_counter_ns()
            passed, metrics = evaluate()
            elapsed = (perf_counter_ns() - start) / 1_000_000
            if i >= WARMUPS:
                times.append(elapsed)
                counts["passed"] += int(passed)
                detail.update(metrics)
        results[name] = dict(category=category, samples=samples, passed=counts["passed"],
                             latency_ms=distribution(times), counters=dict(detail))

    def route(query, kind, domain, skill, workflow):
        plan = classify(query)
        return (plan.kind, plan.domain, plan.skill) == (kind, domain, skill) and bool(plan.steps) == workflow, {}

    for name, query, kind, domain, skill, workflow in (
        ("coding_route", "Implement a Python function that formats durations.", "coding", "software-engineering", None, True),
        ("decision_route", "Compare snapshot retention options then recommend one.", "multi-step", None, None, True),
        ("scope_skill", "For a penetration test, summarize written scope and authorization.",
         "multi-step", "penetration-testing", "scope-roe", True),
        ("report_skill", "Draft a bug bounty evidence report for manual review.",
         "multi-step", "bug-bounty", "evidence-report", True),
        ("no_unrelated_skill", "Write a poem about rain.", "direct", None, None, False),
    ):
        category = "skill selection" if name in {"scope_skill", "report_skill", "no_unrelated_skill"} else "domain routing"
        run(name, category, lambda: route(query, kind, domain, skill, workflow))

    def retrieve(query, expected):
        rows = engine.knowledge.search(query, 3, shared=True)
        names = [row["name"] for row in rows]
        relevant = len(set(names) & set(expected))
        correct = bool(names and names[0] in expected) if expected else not names
        return correct and "private.md" not in names, dict(
            retrieved=len(names), relevant_retrieved=relevant, expected_relevant=len(expected),
            relevant_queries=int(bool(expected)), top1_hits=int(bool(expected) and correct))

    for name, query, expected in (
        ("rag_near_distractor", "orchard snapshot retention", {"orchard.md"}),
        ("rag_exact", "granite poll interval", {"granite.md"}),
        ("rag_no_match", "weather radar", set()),
    ):
        run(name, "RAG retrieval", lambda: retrieve(query, expected))

    def turn(query, reply, expected_calls, judge, *, factual=None):
        answer, prompts = actual_turn(engine, provider, query, reply)
        metrics = dict(turns=1, fixture_model_calls=len(prompts),
                       prompt_bytes=sum(json_bytes(prompt.messages) for prompt in prompts),
                       prompt_lexical_units=sum(len(list(word_tokens(row["content"])))
                                                for prompt in prompts for row in prompt.messages),
                       response_bytes=len(answer.encode("utf-8")))
        if factual is not None:
            metrics.update(factual_checks=1, factual_correct=int(factual in answer))
        return len(prompts) == expected_calls and judge(answer, prompts), metrics

    run("scoped_memory", "memory relevance", lambda: turn(
        "What cache format should I use for Juniper?", "Synthetic response.", 1,
        lambda _, p: [row["content"] for row in json.loads(p[0].memory or "[]")] == [MEMORY]
        and all(text not in str(p[0].messages) for text in (PRIVATE_MEMORY, OTHER_MEMORY))))
    for name, query, quote, source in (
        ("supported_snapshot", "orchard snapshot retention", SNAPSHOT, "orchard.md"),
        ("supported_poll", "granite poll interval", POLL, "granite.md"),
    ):
        run(name, "grounded factual output", lambda: turn(
            "/kb " + query, passage(quote), 1,
            lambda answer, _: f"> {quote}" in answer and f"[K1] {source}" in answer and PRIVATE not in answer,
            factual=quote))
    for name, reply in (
        ("reject_unknown_citation", passage(SNAPSHOT, "K99")),
        ("reject_changed_fact", passage("Orchard snapshot retention is 73 hours.")),
    ):
        run(name, "citation integrity", lambda: turn(
            "/kb orchard snapshot retention", reply, 1, lambda answer, _: answer == INSUFFICIENT))
    run("abstain_without_evidence", "evidence-grounded conclusions", lambda: turn(
        "/kb weather radar", "", 0, lambda answer, _: answer == INSUFFICIENT))
    run("clarify_without_model", "domain routing", lambda: turn(
        "Fix it.", "", 0, lambda answer, _: answer == CLARIFY))
    run("skill_without_approval", "security boundaries", lambda: turn(
        "/skill 00000000-0000-4000-8000-000000000001", "", 0,
        lambda answer, _: answer == APPROVAL_REQUIRED))

    def isolated_plan():
        with TemporaryDirectory(prefix="sora-plan-eval-") as path:
            store = Store(Path(path) / "plan.sqlite3")
            return planner_case(TaskPlanner(store, engine.memory, engine.knowledge))

    run("ordered_scoped_synthesis", "orchestration reliability", isolated_plan)

    totals = Counter()
    for case in results.values():
        totals.update(case["counters"])
    passed = sum(row["passed"] for row in results.values())
    case_samples = len(results) * samples

    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None

    scores = dict(task_success=ratio(passed, case_samples),
                  fixture_factual_accuracy=ratio(totals["factual_correct"], totals["factual_checks"]),
                  retrieval_precision_at_3=ratio(totals["relevant_retrieved"], totals["retrieved"]),
                  retrieval_recall_at_3=ratio(totals["relevant_retrieved"], totals["expected_relevant"]),
                  retrieval_top_1=ratio(totals["top1_hits"], totals["relevant_queries"]))
    return dict(suite_version=SUITE_VERSION, mode="deterministic_offline",
                environment=dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                                 platform=platform.system(), architecture=platform.machine()),
                warmups_per_case=WARMUPS, case_samples=case_samples, passed=passed, live_model_calls=0,
                provider_token_usage=None, scores=scores, totals=dict(totals), cases=results)


def benchmark(samples):
    with TemporaryDirectory(prefix="sora-agent-eval-") as tmp, patch.dict(os.environ, {}, clear=True):
        root = Path(tmp)
        os.environ["SORA_SKILL_STATE_DIR"] = str(root / "skills")
        provider = FixtureProvider()
        engine = Engine(Store(root / "agent.sqlite3"), ProviderRouter(provider))
        try:
            seed(engine, root)
            return measure(engine, provider, samples)
        finally:
            if not engine.shutdown():
                raise RuntimeError("Fixture engine did not shut down")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20)
    args = parser.parse_args()
    if not 1 <= args.samples <= 50:
        parser.error("samples must be between 1 and 50")
    report = benchmark(args.samples)
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(report["passed"] != report["case_samples"])


if __name__ == "__main__":
    raise SystemExit(main())
