import json
import sqlite3
import tempfile
from pathlib import Path
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.conversation.deep_research import Limits, questions_from_plan, render_answer
from app.conversation.engine import Engine
from app.conversation.evidence import INSUFFICIENT
from app.conversation.providers import ProviderFailure, ProviderRouter
from app.conversation.reasoning import classify, message_bytes
from app.conversation.store import Store
from app.conversation.usage import Attempt


QUERY = "/research What is the calibration frequency?"
QUOTE = "The factory calibration frequency is 45 hertz."
PLANNER = '["factory calibration frequency","FACTORY CALIBRATION FREQUENCY","calibration schedule","extra question"]'


def section(citation="K1", quote=QUOTE):
    return {"step": 1, "status": "supported", "passages": [{"citation": citation, "quote": quote}]}


def answer(*sections):
    return json.dumps({"sections": sections})


class Fixture:
    name = model = "fake"
    configured = True
    demo = True
    timeout = 3

    def __init__(self):
        self.calls = []
        self.responses = [PLANNER, answer(section())]
        self.wait_at = None
        self.waiting = Event()
        self.fail_at = None
        self.failure = "research_quota"

    def stream(self, history, control):
        call = len(self.calls)
        prepared = control.prompt
        self.calls.append((prepared, control.max_output_tokens))
        attempt = Attempt(category=control.category)
        control.attempts.append(attempt)
        control.on_attempt(attempt, call)
        if call == self.wait_at:
            self.waiting.set()
            control.event.wait(4)
            control.check()
        if call == self.fail_at:
            raise ProviderFailure(self.failure)
        yield self.responses[call]
        attempt.success = True


class DeepResearch(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / "chat.sqlite")
        self.provider = Fixture()
        self.engine = Engine(self.store, ProviderRouter(self.provider))
        self.addCleanup(self.engine.shutdown)
        self.chat = self.store.create()["id"]

    def seed(self):
        self.engine.knowledge.ingest_upload("calibration.txt", QUOTE.encode(), approve=True, share=True)
        self.engine.knowledge.ingest_upload(
            "private.txt", b"Factory calibration frequency is a private placeholder.",
            approve=True, share=False,
        )

    @patch("app.conversation.deep_research.search")
    def test_opt_in_web_evidence_is_cited_and_checked(self, search):
        self.engine.research_limits = Limits(steps=1, web=True)
        search.return_value = [
            dict(name="English Wikipedia", heading="", version="", document="42",
                 chunk_id="lead", body=QUOTE, url="https://en.wikipedia.org/?curid=42", web=True)
        ]
        self.provider.responses = [answer(section("W1")), answer(section("W1", "Made up."))]
        row = self.result(self.submit())
        self.assertIn(QUOTE, row["text"])
        self.assertIn("https://en.wikipedia.org/?curid=42", row["text"])
        self.assertIn("Searching English Wikipedia", row["text"])
        self.assertEqual(search.call_count, 1)
        row = self.result(self.submit())
        self.assertIn("insufficient verified evidence", row["text"])
        self.assertNotIn("Made up.", row["text"])

    def submit(self, text=QUERY):
        return self.engine.submit(self.chat, str(uuid4()), text)

    def result(self, mid):
        # The worker persists usage after the terminal message. Let it finish
        # before opening a separate reader. It needs engine.lock to unregister.
        with self.engine.lock:
            active = self.engine.active.get(mid)
        if active:
            worker = active[1]
            worker.join(5)
            self.assertFalse(worker.is_alive(), "research turn did not reach a terminal state")
        row = self.store.message(mid)
        self.assertNotEqual(row["state"], "streaming")
        return row

    def test_explicit_mode_and_bounded_plan(self):
        self.assertEqual(classify(QUERY).kind, "deep-research")
        self.assertNotEqual(classify("do some research").kind, "deep-research")
        self.assertEqual(questions_from_plan(PLANNER, "fallback", 2),
                         ["factory calibration frequency", "calibration schedule"])
        self.assertEqual(questions_from_plan("invalid", "fallback", 2), ["fallback"])
        self.assertEqual(questions_from_plan(json.dumps([None, "x" * 241]), "fallback", 2), ["fallback"])

    def test_limits_audit_and_shared_evidence(self):
        self.seed()
        self.engine.research_limits = Limits(steps=2)
        mid = self.submit()
        row = self.result(mid)
        self.assertEqual(row["state"], "completed")
        self.assertIn("Checking the knowledge base (2/2)", row["text"])
        self.assertNotIn("extra question", row["text"])
        self.assertIn(QUOTE, row["text"])
        self.assertIn("[K1] calibration.txt", row["text"])
        self.assertIn(INSUFFICIENT, row["text"])
        prompts, caps = zip(*self.provider.calls)
        self.assertEqual(len(prompts), 2)
        for prompt in prompts:
            self.assertEqual(prompt.plan.domain, "deep-research")
            self.assertIn("Follow the current planning or synthesis JSON contract.", prompt.messages[0]["content"])
        self.assertEqual(sum(caps), 1536)
        self.assertLessEqual(sum(1 + sum(map(message_bytes, p.messages)) for p in prompts), 24000)
        self.assertNotIn("private placeholder", str(prompts))
        self.assertEqual(str(prompts[-1].messages).count(QUOTE), 1)
        with self.store.tx(False) as db:
            events = [r[0] for r in db.execute("SELECT event FROM events WHERE message=? ORDER BY seq", (mid,))]
            usage = [r[0] for r in db.execute("SELECT task_category FROM model_usage ORDER BY attempt_index")]
        self.assertEqual(events[-5:],
                         ["research_planning", "research_retrieval", "research_retrieval",
                          "research_synthesis", "completed"])
        self.assertEqual(usage, ["deep research", "deep research"])

    def test_independent_supported_section_survives_malformed_sibling(self):
        self.seed()
        self.engine.research_limits = Limits(steps=2)
        self.provider.responses = [PLANNER, answer(section(), {"status": "supported", "passages": []})]
        result = self.result(self.submit())["text"]
        self.assertIn(QUOTE, result)
        self.assertIn("[K1] calibration.txt", result)
        self.assertIn("### 2. calibration schedule", result)
        self.assertIn(INSUFFICIENT, result)
        self.assertEqual(len(self.provider.calls), 2)

    def test_duplicate_steps_cannot_supply_a_quote_but_independent_step_survives(self):
        self.seed()
        sources = self.engine.knowledge.context("factory calibration frequency")
        result = render_answer(answer(section(), section(), dict(section(), step=2)),
                               ["ambiguous", "supported", "omitted"], sources)
        self.assertIn("### 1. ambiguous\n\n" + INSUFFICIENT, result)
        self.assertIn("### 2. supported", result)
        self.assertEqual(result.count(QUOTE), 1)

    def test_reject_forged_quote_and_id(self):
        self.seed()
        sources = self.engine.knowledge.context("factory calibration frequency")
        for bad in (section("K99"), section(quote="The factory calibration frequency is 99 hertz."),
                    section(quote="5 hertz"), dict(section(), step=True)):
            with self.subTest(bad=bad):
                self.assertEqual(render_answer(answer(bad), ["frequency"], sources), INSUFFICIENT)
        self.assertEqual(render_answer(answer(section(), section()), ["frequency"], sources), INSUFFICIENT)

    def test_cancel_during_synthesis_publishes_no_unverified_answer(self):
        self.seed()
        self.provider.wait_at = 1
        mid = self.submit()
        self.assertTrue(self.provider.waiting.wait(2))
        self.assertIn("Checking excerpts", self.store.message(mid)["text"])
        self.assertEqual(self.engine.cancel(mid), "cancelled")
        self.assertNotIn(QUOTE, self.result(mid)["text"])

    def test_quota_failure_does_not_retry_or_publish_excerpts(self):
        self.seed()
        self.provider.fail_at = 1
        row = self.result(self.submit())
        self.assertEqual((row["state"], row["error"]), ("failed", "research_quota"))
        self.assertIn("quota limit was reached", row["text"])
        self.assertNotIn(QUOTE, row["text"])
        self.assertEqual(len(self.provider.calls), 2)

    def test_result_waits_for_post_terminal_usage_writer(self):
        self.seed()
        self.provider.fail_at = 1
        writing = Event()

        def hold_writer(*args):
            with sqlite3.connect(self.store.path) as db:
                db.execute("BEGIN EXCLUSIVE")
                writing.set()
                # Longer than the store's busy timeout, within the fixture deadline.
                Event().wait(.6)

        with patch.object(self.store, "record_usage", side_effect=hold_writer):
            mid = self.submit()
            self.assertTrue(writing.wait(3))
            row = self.result(mid)
        self.assertEqual((row["state"], row["error"]), ("failed", "research_quota"))
        self.assertNotIn(QUOTE, row["text"])
        self.assertEqual(len(self.provider.calls), 2)

    def test_timeout_uses_shared_turn_deadline(self):
        self.engine.research_limits = Limits(seconds=1)
        self.provider.wait_at = 0
        row = self.result(self.submit())
        self.assertEqual((row["state"], row["error"]), ("failed", "provider_timeout"))
        self.assertIn("time limit was reached", row["text"])
        self.assertEqual(len(self.provider.calls), 1)

    def test_no_evidence_skips_second_call(self):
        row = self.result(self.submit())
        self.assertEqual(row["state"], "completed")
        self.assertIn(INSUFFICIENT, row["text"])
        self.assertEqual(len(self.provider.calls), 1)

    def test_single_step_skips_planner(self):
        self.seed()
        self.engine.research_limits = Limits(steps=1)
        self.provider.responses = [answer(section())]
        row = self.result(self.submit())
        self.assertIn(QUOTE, row["text"])
        self.assertEqual([cap for _, cap in self.provider.calls], [1536])

    def test_configuration_rejects_invalid_limits(self):
        with patch.dict("os.environ", {"SORA_RESEARCH_MAX_STEPS": "6"}):
            with self.assertRaisesRegex(ValueError, "MAX_STEPS"):
                Limits.from_env()

    def test_research_keeps_starting_provider_when_owner_switches(self):
        self.seed()
        for deconfigured in (False, True):
            with self.subTest(deconfigured=deconfigured):
                starting, next_provider = Fixture(), Fixture()
                starting.name, starting.model = "starting fixture", "model-a"
                next_provider.name, next_provider.model = "next fixture", "model-b"
                starting.demo = next_provider.demo = False
                self.engine.router = ProviderRouter(starting, (next_provider,))
                planning, resume = Event(), Event()
                ordinary_stream = starting.stream
                deadlines = []

                def pause_after_planning(history, control):
                    deadlines.append(control.deadline)
                    yield from ordinary_stream(history, control)
                    if len(starting.calls) == 1:
                        planning.set()
                        if not resume.wait(2):
                            raise AssertionError("test did not release planner")
                        control.check()

                starting.stream = pause_after_planning
                mid = self.submit()
                try:
                    self.assertTrue(planning.wait(2))
                    with self.engine.lock:
                        previous, selected = self.engine.router.select(next_provider.name)
                        self.assertIs(previous, starting)
                        self.assertIs(selected, next_provider)
                        if deconfigured:
                            starting.configured = False
                finally:
                    resume.set()
                row = self.result(mid)
                self.assertEqual((row["provider"], row["model"]), (starting.name, starting.model))
                self.assertEqual(next_provider.calls, [])
                self.assertEqual(self.engine.router.status()["state"], "DISCONNECTED")
                if deconfigured:
                    self.assertEqual((row["state"], row["error"]), ("failed", "provider_not_configured"))
                    self.assertIn("starting provider is no longer configured", row["text"])
                    self.assertNotIn(QUOTE, row["text"])
                    self.assertEqual(len(starting.calls), 1)
                else:
                    self.assertEqual(row["state"], "completed")
                    self.assertIn(QUOTE, row["text"])
                    self.assertEqual([cap for _, cap in starting.calls], [256, 1280])
                    self.assertEqual(len(deadlines), 2)
                    self.assertEqual(deadlines[0], deadlines[1])


def test_incremental_budget_matches_the_wire_for_escaped_multilingual_evidence():
    from types import SimpleNamespace

    from app.conversation.deep_research import SYNTHESIZE, run
    from app.conversation.providers import Control
    from app.conversation.reasoning import assemble

    question = 'পর্যালোচনা "লক" \\ rotation'
    plan = classify("/research " + question)
    first = dict(document="a", chunk_id=1, body='প্রথম লাইন "ক" \\ পথ\n\tদ্বিতীয়')
    second = dict(document="b", chunk_id=2, body='পরের "উদ্ধৃতি"\nEmoji 😀')
    too_large = dict(document="c", chunk_id=3, body="দীর্ঘ" * 5000)
    fetched = json.dumps([too_large, first, first, second, too_large], ensure_ascii=False)
    narrow = [dict(first, citation="K1")]
    full = [*narrow, dict(second, citation="K2")]

    def expected(evidence):
        text = SYNTHESIZE + "\n" + json.dumps(
            {"question": question, "subquestions": [question], "evidence": evidence},
            ensure_ascii=False,
        )
        return assemble([{"role": "user", "text": text}], plan, budget=32768)

    whole = expected(full)
    wire_size = 1 + sum(map(message_bytes, whole.messages))
    for provider_limit, turn_limit, expected_evidence in (
        (wire_size, 32768, full), (32768, wire_size, full),
        (wire_size - 1, 32768, narrow), (32768, wire_size - 1, narrow),
    ):
        captured = []

        def stream(_history, control):
            captured.append(control.prompt.messages)
            yield answer(section(quote=first["body"]))

        run(SimpleNamespace(configured=True, stream=stream), Control(5),
            SimpleNamespace(context=lambda *_: fetched), plan, question,
            Limits(steps=1, input_bytes=turn_limit), prompt_budget=provider_limit,
            knowledge_limit=5, progress=lambda *_: None)
        assert captured == [expected(expected_evidence).messages]


def test_held_out_research_evidence_labels():
    from scripts.evaluate_research_evidence import CASES, exercise, seed

    with tempfile.TemporaryDirectory() as directory, patch(
        "app.conversation.deep_research.search", side_effect=AssertionError("no network")
    ):
        kb = seed(Path(directory))
        for case in CASES:
            result = exercise(kb, case)
            assert result["pass"], result
            assert result["retrieved"] == result["packed"] == result["required"], result
            assert result["valid_citations"] == result["citations"], result
            assert not (result["unsupported"] or result["private_or_stale"]), result
            if case.name == "same-source-reuse":
                assert (result["rows"], result["calls"]) == (1, 2), result


def test_alternate_windows_never_displace_original_local_or_web_rows():
    from types import SimpleNamespace

    from app.conversation.deep_research import run
    from app.conversation.providers import Control

    q = "Compare the filter and sensor schedules."
    plan = classify("/research " + q)
    first = dict(document="a", chunk_id=1, body="filter schedule", excerpt_start=0, excerpt_end=15)
    other = dict(document="b", chunk_id=2, body="sensor bulletin")
    alternate = dict(first, body="sensor schedule", excerpt_start=600, excerpt_end=615)
    web = dict(document="a", chunk_id=1, body="public schedule", web=True)

    def captured(prompt_budget):
        prompts = []

        def stream(_history, control):
            prompts.append(control.prompt)
            if len(prompts) == 1:
                yield '["filter schedule", "sensor schedule"]'
            else:
                yield '{"sections":[]}'

        def context(query, _limit):
            return json.dumps([first] if query == "filter schedule"
                              else [first, alternate, other, alternate])

        with patch("app.conversation.deep_research.search", return_value=[web]):
            run(SimpleNamespace(configured=True, stream=stream), Control(5),
                SimpleNamespace(context=context), plan, q, Limits(steps=2, web=True),
                prompt_budget=prompt_budget, knowledge_limit=4, progress=lambda *_: None)
        wire = prompts[-1].messages
        return (json.loads(wire[-1]["content"].split("\n", 1)[1])["evidence"],
                1 + sum(map(message_bytes, wire)))

    rows, size = captured(32768)
    expected = [dict(first, citation="K1"), dict(other, citation="K2"), dict(web, citation="W3")]
    extra = dict(alternate, citation="K4")
    assert rows == [*expected, extra]
    extra_cost = len(json.dumps(json.dumps(extra, ensure_ascii=False),
                                ensure_ascii=False).encode("utf-8"))
    assert captured(size - extra_cost)[0] == expected
    assert captured(size - 1)[0] == expected


def test_research_does_not_treat_documents_as_independent_corroboration():
    quote = "The panel requires a manual reset after calibration."
    copied = "According to the manual, the panel requires a manual reset after calibration."
    rows = [
        {"citation": "K1", "name": "Panel manual", "document": "manual", "chunk_id": 1,
         "body": quote, "heading": None, "version": "edition 4", "url": None},
        {"citation": "K2", "name": "Service summary", "document": "summary", "chunk_id": 2,
         "body": copied, "heading": None, "version": "revision 2", "url": None},
    ]
    item = section(quote=quote)
    item["passages"].append({"citation": "K2", "quote": copied})
    shown = render_answer(answer(item), ["calibration reset"], json.dumps(rows))
    assert quote in shown and copied in shown
    assert "edition 4" in shown and "revision 2" in shown
    assert "Source independence is not verified" in shown


def test_dense_research_preserves_reference_evidence_under_same_wire_budget(monkeypatch):
    import random
    import uuid

    from app.conversation import knowledge
    from scripts.research_resource_eval import benchmark

    # Freeze generated IDs and timestamps so tie-breaks are the same as the
    # verified #120 comparison. This fixture has synthetic Markdown, not code.
    random_ids = random.Random(1)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=random_ids.getrandbits(128), version=4))
    monkeypatch.setattr(knowledge, "stamp", lambda: "2026-01-01T00:00:00Z")
    dense = benchmark(1)["research_dense"]
    assert dense["model_calls"] == 2
    assert dense["selected_evidence_count"] == 29
    assert dense["evidence_order_sha256"] == "ddd2a6874f934ffef2a3990df084aea980b533f08e88f66eeb25d78e8d7ea0c9"
    assert dense["prompt_bytes"] <= 24000
