"""Benchmark the offline SORA conversation path using disposable synthetic data."""
import argparse
import http.client
import json
import os
import platform
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.conversation.auth import auth_path, initialize
from app.conversation.reasoning import assemble, classify, prepare
from app.conversation.server import make_server
from app.conversation.skill_execution import Approval, Journal, execute, plan_task
from app.conversation.skills import Registry
from app.conversation.workspace_tools import READ_PERMISSION
from scripts.context_performance import distribution

DOCUMENTS = 36
MEMORIES = 48
HISTORY_PAIRS = 12
WARMUP = 3
EVIDENCE = "The orchid cache expires after twelve seconds."
REPORT = "Compare the orchid cache options then prepare an evidence report."
REQUESTS = {"direct": "What is a prism?", "multi-step": REPORT, "knowledge": "/kb orchid cache"}


class FixtureProvider:
    name, model = "Offline fixture", "deterministic"
    demo = configured = True
    timeout = 5

    def __init__(self):
        self.prompt_size = 0

    def stream(self, history, control):
        self.prompt_size = len(json.dumps(control.prompt.messages, ensure_ascii=False, separators=(",", ":")).encode())
        if control.knowledge:
            yield json.dumps({"status": "supported", "passages": [{"citation": "K1", "quote": EVIDENCE}]})
        else:
            yield "Synthetic "
            yield "answer"


def request(server, route, status, *, payload=None, cookie=""):
    conn = http.client.HTTPConnection(*server.server_address, timeout=8)
    try:
        headers = {"Cookie": cookie, "Origin": f"http://127.0.0.1:{server.server_port}"}
        if payload is not None:
            headers.update({"Content-Type": "application/json", "X-MY-Agent": "1"})
        conn.request("GET" if payload is None else "POST", f"/api/v1/{route}",
                     None if payload is None else json.dumps(payload), headers)
        response = conn.getresponse()
        data = response.read()
        if response.status != status:
            raise RuntimeError(f"Benchmark HTTP expected {status}, got {response.status}")
        if response.getheader("Content-Type") == "text/event-stream":
            events = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: ")]
            if events[-1]["state"] != "completed":
                raise RuntimeError("Benchmark turn failed")
            return "".join(event["delta"] for event in events)
        return json.loads(data), response.getheader("Set-Cookie")
    finally:
        conn.close()


def seed(root, engine):
    for index in range(DOCUMENTS):
        source = root / f"reference-{index}.md"
        body = EVIDENCE if index == 0 else f"Fixture archive index {index} is retained for review."
        source.write_text(f"# Synthetic reference\n{body}")
        engine.knowledge.ingest(source, approve=True, share=True)
    for index in range(MEMORIES):
        engine.memory.save("personal", "", f"cache-{index}", f"Use orchid cache configuration profile {index}.",
                           confirmed=True, share=True)


def measure(root, server, provider, samples):
    engine = server.engine
    registry = Registry()
    journal = Journal(root / "tool-ledger")
    workspace = root / "workspace"
    workspace.mkdir(mode=0o700)
    artifact = workspace / "sample.txt"
    artifact.write_text("Synthetic artifact\n" * 64)
    artifact.chmod(0o600)
    history = [{"role": role, "text": f"Turn {index}: " + ("fixture context " * 15)}
               for index in range(HISTORY_PAIRS) for role in ("user", "assistant")]
    history.append({"role": "user", "text": REPORT})
    plan = classify(REPORT, has_history=True)
    references = tuple(registry.references(REPORT))
    memory = engine.memory.context(REPORT, history, 3, 1200)
    values, sizes = defaultdict(list), defaultdict(list)

    def timed(name, action):
        start = time.perf_counter_ns()
        result = action()
        if index >= WARMUP:
            values[name].append((time.perf_counter_ns() - start) / 1_000_000)
        return result

    _, cookie = request(server, "auth/login", 200, payload={"password": "synthetic offline fixture"})
    cookie = cookie.split(";", 1)[0]
    cpu_start = time.process_time()
    wall_start = time.monotonic()
    for index in range(samples + WARMUP):
        if index == WARMUP:
            cpu_start = time.process_time()
            wall_start = time.monotonic()
        for kind, query in REQUESTS.items():
            timed(f"classify_{kind}", lambda: classify(query))
        timed("memory_retrieval", lambda: engine.memory.context("orchid cache", history, 3, 1200))
        timed("rag_retrieval", lambda: engine.knowledge.context("orchid cache"))
        timed("skill_selection", lambda: registry.references(REPORT))
        timed("prompt_assembly", lambda: assemble(history, plan, memory=memory, references=references,
                                                  budget=engine.prompt_bytes))
        prompt = timed("prompt_prepare_including_retrieval", lambda: prepare(
            history, plan, engine.memory, engine.knowledge, history_chars=None,
            budget=engine.prompt_bytes, memory_limit=3, memory_budget=1200, knowledge_limit=4))
        if index >= WARMUP:
            sizes["prepared_multi_step_with_history"].append(
                len(json.dumps(prompt.messages, ensure_ascii=False, separators=(",", ":")).encode()))
        tool_plan = plan_task(registry, "evidence report", workspace, artifact.name, str(uuid.uuid4()))
        approval = Approval(tool_plan, tool_plan.digest(), frozenset({READ_PERMISSION}), True)
        result = timed("two_step_tool_dispatch", lambda: execute(tool_plan, approval, journal))
        if result["status"] != "completed":
            raise RuntimeError("Benchmark tool failed")
        for kind, query in REQUESTS.items():
            chat, _ = request(server, "conversations", 201, payload={}, cookie=cookie)

            def exchange():
                turn, _ = request(server, f"conversations/{chat['id']}/messages", 202, cookie=cookie,
                                  payload={"text": query, "request_id": str(uuid.uuid4())})
                return request(server, f"messages/{turn['id']}/events", 200, cookie=cookie)

            answer = timed(f"http_sse_{kind}", exchange)
            if (EVIDENCE if kind == "knowledge" else "Synthetic answer") not in answer:
                raise RuntimeError("Benchmark response mismatch")
            if index >= WARMUP:
                sizes[f"http_sse_{kind}"].append(provider.prompt_size)
    wall = time.monotonic() - wall_start
    cpu = time.process_time() - cpu_start
    memory = {}
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            field, _, value = line.partition(":")
            if field in {"VmRSS", "VmHWM"}:
                memory[field] = int(value.split()[0])
    except OSError:
        pass
    return {"latency_ms": {key: distribution(rows) for key, rows in values.items()},
            "prompt_bytes": {key: distribution(rows) for key, rows in sizes.items()},
            "wall_seconds": round(wall, 3), "process_cpu_seconds": round(cpu, 3),
            "process_memory_kib": memory}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=40)
    args = parser.parse_args()
    if not 20 <= args.samples <= 200:
        parser.error("samples must be between 20 and 200")
    with TemporaryDirectory(prefix="sora-final-qa-") as temp, patch.dict(os.environ, {}, clear=True):
        root = Path(temp)
        database = root / "benchmark.sqlite3"
        initialize(auth_path(database), "synthetic offline fixture")
        provider = FixtureProvider()
        server = make_server(database, provider, 0)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .02})
        thread.start()
        try:
            seed(root, server.engine)
            report = measure(root, server, provider, args.samples)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
            server.db_lock.close()
    print(json.dumps({"environment": {"python": platform.python_version(), "system": platform.system(),
                                      "kernel": platform.release(), "architecture": platform.machine(),
                                      "visible_logical_cpus": os.cpu_count()},
                      "fixture": {"documents": DOCUMENTS, "memories": MEMORIES, "history_pairs": HISTORY_PAIRS,
                                  "samples_per_metric": args.samples, "warmups": WARMUP}, **report}, indent=2))


if __name__ == "__main__":
    main()
