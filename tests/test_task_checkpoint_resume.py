"""Independent synthetic labels for the local checkpoint resume transition."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.store import Problem, Store
from app.conversation.task_planner import TaskPlanner


class TestCheckpointResume(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "fixture.sqlite"
        self.restart()
        self.project = self.ws.create(dict(kind="pentest", name="Synthetic project"))["id"]
        self.target = self.ws.add(self.project, "target", dict(host="fixture.example"))["id"]
        self.grant()
        self.finding = self.ws.add(self.project, "finding", dict(
            target=self.target, title="Document review", description="Synthetic record"))["id"]
        self.add_evidence("Initial note")
        self.ident = self.planner.create(self.project, dict(
            goal="review_evidence", finding=self.finding))["id"]

    def restart(self):
        store = Store(self.path)
        self.planner = TaskPlanner(store, Memory(store.tx), Knowledge(store.tx))
        self.ws = self.planner.ws

    def grant(self):
        self.ws.add(self.project, "authorization", dict(
            target=self.target, written_permission="Synthetic review", rules_of_engagement="Read only",
            expires="2099-01-01T00:00:00Z", operations=["assessment_plan", "evidence_review"], approve=True))

    def add_evidence(self, text):
        self.ws.add(self.project, "evidence", dict(finding=self.finding, name=text, text=text))

    def act(self, action, **body):
        return self.planner.action(self.project, self.ident, action, body)

    def checkpoint(self):
        self.act("approve", approve=True)
        return self.act("advance", step="inspect_evidence")

    def generation(self):
        return {"generation": self.act("status")["generation"]}

    def assert_rejected_without_work(self, code, token):
        before = self.act("status")
        with patch.object(self.planner, "_execute", wraps=self.planner._execute) as execute:
            with self.assertRaisesRegex(Problem, code):
                self.act("resume", approve=True, **token)
            execute.assert_not_called()
        self.assertEqual(self.act("status"), before)

    def test_restart_rejects_added_evidence_before_ready(self):
        self.checkpoint()
        self.restart()
        self.add_evidence("New note")
        self.assert_rejected_without_work("task_evidence_changed", self.generation())

    def test_pause_rejects_changed_review_with_same_snapshot(self):
        checked = self.checkpoint()
        self.act("pause")
        snapshot = checked["steps"][0]["snapshot"]
        self.ws.assessment(self.project, self.finding, dict(
            snapshot=snapshot, approve=True, outcome="verified", reason="Owner checked synthetic note",
            cvss_score=None, cvss_version=None))
        self.assertEqual(self.ws.assessment(self.project, self.finding)["snapshot"], snapshot)
        self.assert_rejected_without_work("task_evidence_changed", self.generation())

    def test_overflow_invalidates_checkpoint(self):
        for index in range(39):
            self.add_evidence("Fixture note " + str(index))
        self.checkpoint()
        self.restart()
        self.add_evidence("Outside the bounded window")
        report = self.ws.assessment(self.project, self.finding)
        self.assertFalse(report["complete"])
        self.assert_rejected_without_work("task_evidence_changed", self.generation())

    def test_valid_checkpoint_reused_with_fresh_approval_and_in_order(self):
        self.checkpoint()
        self.restart()
        gen = self.generation()
        self.assert_rejected_without_work("task_state_conflict", {})
        with patch.object(self.planner, "_execute", wraps=self.planner._execute) as execute:
            self.assertEqual(self.act("resume", approve=True, **gen)["attempts"], 1)
            with self.assertRaisesRegex(Problem, "task_state_conflict"):
                self.act("advance", step="inspect_evidence", **gen)
            self.assertEqual(self.act("advance", step="synthesize", **gen)["attempts"], 2)
            self.assertEqual(execute.call_count, 1)

    def test_change_after_resume_still_blocks_result(self):
        self.checkpoint()
        self.restart()
        gen = self.generation()
        self.act("resume", approve=True, **gen)
        self.add_evidence("Later edit")
        with self.assertRaisesRegex(Problem, "task_evidence_changed"):
            self.act("advance", step="synthesize", **gen)
        self.assertIsNone(self.act("status")["result"])

    def test_cancelled_checkpoint_cannot_resume(self):
        self.checkpoint()
        self.restart()
        gen = self.generation()
        self.act("cancel")
        self.assert_rejected_without_work("task_state_conflict", gen)

    def test_replaced_grant_is_rejected_before_checkpoint_read(self):
        self.checkpoint()
        self.restart()
        gen = self.generation()
        self.grant()
        with patch.object(self.ws, "_evidence_window", wraps=self.ws._evidence_window) as window:
            with self.assertRaisesRegex(Problem, "task_authorization_changed"):
                self.act("resume", approve=True, **gen)
            window.assert_not_called()

    def test_paused_without_checkpoint_does_not_read_evidence(self):
        self.act("approve", approve=True)
        self.act("pause")
        with patch.object(self.ws, "_evidence_window", wraps=self.ws._evidence_window) as window:
            self.assertEqual(self.act("resume", approve=True, **self.generation())["attempts"], 0)
            window.assert_not_called()
