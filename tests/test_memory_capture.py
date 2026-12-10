"""Focused offline measurements of capture, recall, and consent boundaries."""

import json
from statistics import median
from time import perf_counter_ns
from uuid import uuid4

import test_conversation_engine as fixture
from app.conversation.memory import Memory
from app.conversation.memory_capture import capture
from app.conversation.store import Store
import test_memory_ui as memory_fixture


def test_temporal_recall_and_capture_metrics(tmp_path):
    memory = Memory(Store(tmp_path / "conversations.sqlite3").tx, embedder=None)
    goal = "For project Cedar Ridge, the objective is to calibrate the reference probe."
    assert capture(memory, goal) == "disabled"
    memory.set_capture(True)
    assert capture(memory, goal) == "saved"
    assert {capture(memory, goal.upper()) for _ in range(5)} == {"existing"}
    assert capture(memory, goal.replace("reference probe", "flow sensor")) == "review"
    assert capture(memory, "Correction: " + goal.replace("reference probe", "optical gauge")) == "updated"
    assert capture(memory, "I prefer numbered summaries.") == "saved"
    assert capture(memory, "My editor is Vim.") == "saved"
    assert capture(memory, "/remember @project:juniper the objective is valve testing.", explicit=True) == "saved"
    assert capture(memory, "/remember I verified the system was secure.", explicit=True) == "review"
    assert capture(memory, "I prefer the API key alpha.") == "review"
    assert capture(memory, "I prefer a temporary result today.") == "review"
    assert capture(memory, "/remember account pin 12345678", explicit=True) == "review"
    assert capture(memory, "/remember @project:" + str(uuid4()) + " calibration settings", explicit=True) == "review"
    assert capture(memory, "/remember @project:juniper @project:cedar-ridge sample.", explicit=True) == "review"
    with memory.tx() as db:
        db.execute("UPDATE owner_memories SET expires='2000-01-01T00:00:00+00:00' WHERE project='juniper'")
    cases = (
        ("Cedar Ridge", False, ("objective",)),
        ("Cedar Ridge's objective", False, ("objective",)),
        ("Objective @project:cedar-ridge", False, ("objective",)),
        ("Cedar Ridge's objective", True, ()),
        ("Cedar Ridge and project Juniper objectives", False, ()),
        ("What are my saved preferences?", False, ("preference", "editor")),
        ("me?", False, ("preference", "editor")),
        ("me?", True, ()),
        ("List my saved preferences.", True, ()),
        ("Juniper", False, ()),
        ("Optical gauge @project:wrong", False, ()),
    )
    durations, measured = [], []
    for _ in range(20):
        for query, shared, expected in cases:
            before = perf_counter_ns()
            data = memory.context(query, [], 3, 1200, shared=shared)
            durations.append((perf_counter_ns() - before) / 1_000_000)
            result = json.loads(data or "[]")
            assert {row["topic"] for row in result} == set(expected)
            if query.startswith("Cedar Ridge") and result:
                assert all("optical gauge" in row["content"] for row in result)
            measured.append(len(data.encode()))
    assert len(memory.list()) == 4
    shared = "The Cedar Ridge calibration cadence is quarterly."
    memory.save("project", "cedar-ridge", "cadence", shared, confirmed=True, share=True)
    query = "What is Cedar Ridge's calibration cadence?"
    assert memory.context(query, [], 3, 1200, scope="") == ""
    packed = memory.context(query, [], 3, 1200)
    assert [row["content"] for row in json.loads(packed)] == [shared]
    print(f"shared tag-free recall: 0 -> 1 matching record; {len(packed.encode())} packed bytes")
    print(f"recall={len(cases)}/{len(cases)} unique cases; duplicate prevention=5/5; "
          f"local retrieval p50={median(durations):.3f} ms, p95={sorted(durations)[int(len(durations)*.95)-1]:.3f} ms ({len(durations)} lookups); "
          f"max local result={max(measured)} bytes; cloud injection for automatic records=0 bytes")


class TestMemoryCaptureHTTP(fixture.unittest.TestCase):
    setUp = memory_fixture.OwnerMemoryUI.setUp
    tearDown = memory_fixture.OwnerMemoryUI.tearDown
    start = memory_fixture.OwnerMemoryUI.start
    stop = memory_fixture.OwnerMemoryUI.stop
    req = memory_fixture.OwnerMemoryUI.req
    events = memory_fixture.OwnerMemoryUI.events

    def test_opt_in_local_commands_and_versioned_delete(self):
        self.assertEqual(self.req("POST", "memory/settings", {}), (200, {"enabled": False}))
        self.assertEqual(self.req("POST", "memory/settings", {"enabled": True})[0], 400)
        text = "/remember\n- Project: Cedar Ridge\n- Objective: checklist review\n- Constraint: passive testing"
        draft = self.req("POST", "memory/remember", {"text": text})[1]
        self.assertEqual(draft["status"], "disabled")
        self.assertEqual(draft["draft"]["project"], "cedar-ridge")
        self.assertEqual(self.req("POST", "memory/settings", {"enabled": True, "approve": True})[0], 200)
        self.assertEqual(self.req("POST", "memory/remember", {"text": text})[1]["status"], "saved")
        result, = self.req("POST", "memory/recall", {"text": "Cedar Ridge"})[1]["records"]
        self.assertEqual(result["source"], "owner-auto")
        provider = self.server.engine.router.provider
        original = provider.stream
        calls = []
        def stream(history, control):
            calls.append(control.prompt)
            return original(history, control)

        provider.stream = stream
        self.assertFalse(hasattr(provider, "history"))
        status, turn = self.req("POST", f"conversations/{self.cid}/messages", {
            "text": "I prefer numbered summaries.", "request_id": str(uuid4()),
        })
        self.assertEqual(status, 202)
        self.events(turn["id"])
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0].memory)
        personal, = self.req("POST", "memory/recall", {"text": "What are my saved preferences?"})[1]["records"]
        self.assertEqual(personal["source"], "owner-auto")
        delete = {"project": "cedar-ridge", "id": result["id"], "version": result["version"], "approve": True}
        self.assertEqual(self.req("POST", "memory/delete", delete | {"version": 2})[0], 409)
        self.assertEqual(self.req("POST", "memory/delete", delete)[0], 200)
        self.assertEqual(self.req("POST", "memory/settings", {"enabled": False, "approve": True})[0], 200)
        self.assertEqual(self.req("POST", "memory/remember", {"text": text})[1]["status"], "disabled")
        self.assertEqual(len(calls), 1)
        print("explicit capture, local recall, deletion and mode changes: 0 model calls; ordinary turn: 1 scripted call")
