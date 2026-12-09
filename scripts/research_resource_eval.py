"""Measure local SORA turn resources using synthetic text and a scripted provider."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
import tracemalloc
from unittest.mock import patch

from app.conversation import deep_research
from app.conversation.engine import Engine
from app.conversation.providers import ProviderRouter
from app.conversation.retrieval import json_bytes
from app.conversation.store import Store
from scripts.agent_intelligence_eval import FixtureProvider, SNAPSHOT, actual_turn, passage, seed
from scripts.context_performance import distribution

TOPICS = ("mercury", "quartz", "saffron", "velvet", "alder")
CASES = (
    ("chat", "What cache format should I use for Juniper?", "Synthetic response.", "Synthetic response."),
    ("knowledge", "/kb orchard snapshot retention", passage(SNAPSHOT), SNAPSHOT),
    ("research_sparse", "/research orchard snapshot retention", "", SNAPSHOT),
    ("research_dense", "/research compare all maintenance notes", "", "The mercury maintenance entry"),
)


class Provider(FixtureProvider):
    def stream(self, history, control):
        if control.category == "deep research":
            content = control.prompt.messages[-1]["content"]
            payload = json.loads(content.split("\n", 1)[1])
            sparse = payload["question"] == "orchard snapshot retention"
            if "max_subquestions" in payload:
                self.reply = json.dumps([payload["question"]] if sparse else
                                        [f"{topic} maintenance" for topic in TOPICS])
            else:
                row = payload["evidence"][0]
                quote = SNAPSHOT if sparse else row["body"].split(". ", 1)[0] + "."
                self.reply = json.dumps({"sections": [{"step": 1, "status": "supported",
                    "passages": [{"quote": quote, "citation": row["citation"]}]}]})
        yield from super().stream(history, control)


def profile(call, expected):
    operations = 0
    connect = sqlite3.connect

    def count(_statement):
        nonlocal operations
        operations += 1

    def traced(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(count)
        return db

    with patch.object(sqlite3, "connect", traced), patch.object(
        deep_research, "assemble", wraps=deep_research.assemble
    ) as assemble:
        answer, prompts = call()
    # Prompt ids and timestamps may vary by clone; both are fixed-width.
    if any("unpublished detail" in row["content"] for p in prompts for row in p.messages):
        raise RuntimeError("fixture private text reached the provider")
    if expected not in answer:
        raise RuntimeError("fixture answer did not preserve its expected text")
    outputs = [json.loads(p.messages[-1]["content"].split("\n", 1)[1])["evidence"]
               for p in prompts if '"evidence": [' in p.messages[-1]["content"]]
    evidence_order = [[(r["name"], r["body"], r["citation"]) for r in rows] for rows in outputs]
    return {
        "sqlite_statements": operations,
        "research_assemblies": assemble.call_count,
        "model_calls": len(prompts),
        "prompt_bytes": sum(json_bytes(p.messages) for p in prompts),
        "selected_evidence_count": sum(map(len, outputs)),
        "evidence_order_sha256": sha256(json.dumps(evidence_order).encode()).hexdigest(),
    }


def measure(call, samples, expected):
    for _ in range(2):
        call()
    wall, cpu = [], []
    for _ in range(samples):
        start, cpu_start = perf_counter_ns(), process_time_ns()
        call()
        wall.append((perf_counter_ns() - start) / 1e6)
        cpu.append((process_time_ns() - cpu_start) / 1e6)
    peaks = []
    for _ in range(5):
        tracemalloc.start()
        try:
            call()
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    return {"wall_ms": distribution(wall), "cpu_ms": distribution(cpu),
            "median_peak_python_bytes": sorted(peaks)[2], **profile(call, expected)}


def benchmark(samples):
    with TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=True):
        root = Path(tmp)
        provider = Provider()
        engine = Engine(Store(root / "benchmark.sqlite3"), ProviderRouter(provider))
        engine.research_limits = deep_research.Limits(steps=5)
        engine.knowledge_limit = 12
        seed(engine, root)
        for topic in TOPICS:
            for number in range(10):
                body = (f"The {topic} maintenance entry {number} documents the inspection schedule. "
                        'This fixture includes "quoted text", a backslash \\, and বাংলা.\n\n'
                        "Routine notes cover inspection intervals, reference copies, and document review.")
                engine.knowledge.ingest_upload(f"{topic}-{number}.md", body.encode(), approve=True, share=True)
            engine.knowledge.ingest_upload(f"{topic}-private.md",
                f"{topic} maintenance unpublished detail".encode(), approve=True, share=False)
        return {name: measure(lambda: actual_turn(engine, provider, query, reply), samples, expected)
                for name, query, reply, expected in CASES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=30, choices=range(20, 101), metavar="20..100")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
