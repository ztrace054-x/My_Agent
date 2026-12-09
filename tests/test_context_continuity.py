"""Independent synthetic dialogue checks; no model, web, or tool execution."""
import json
from dataclasses import dataclass
from uuid import uuid4

from app.conversation.reasoning import CLARIFY, classify
from app.conversation.routing import prompt_size
from test_reasoning import service, turn  # noqa: F401 (pytest fixture)


@dataclass(frozen=True)
class Case:
    name: str
    history: tuple[tuple[str, str], ...]
    query: str
    expect: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    clarify: bool = False
    domain: str | None = None
    skill: str | None = None


CASES = (
    Case("en-edit", (("Compare the paper map and the trail app.", "Both show Birch Trail."),
                     ("Thanks", "You're welcome.")),
         "Compare them.", ("Birch Trail",), ("You're welcome.",)),
    Case("bn-summary", (("শিমুলবাড়ির পাঠাগারের সময়সূচি দাও।", "পাঠাগার রবিবার বন্ধ থাকে।"),),
         "এটা সংক্ষেপে বলো।", ("রবিবার বন্ধ",)),
    Case("en-no-antecedent", (("Hi", "Hello"), ("Thanks!", "You're welcome.")),
         "Fix it.", clarify=True),
    Case("bn-no-antecedent", (("হ্যালো", "বলুন"), ("ধন্যবাদ", "You're welcome.")),
         "এটা ঠিক করে দাও।", clarify=True),
    Case("repeated-clarification", (("Fix it.", CLARIFY),), "Debug this.", clarify=True),
    Case("latest-anchor-too-large", (("Earlier seed log.", "OLDER LOG"),
                                     ("The new log details follow.", "নথি " * 3500)),
         "Summarize that.", clarify=True),
    Case("history-redacted-after-route-change", (("Draft a bug bounty finding.", "password=history-fixture"),
                                                ("New coding objective: adjust the layout.", "BLUE BORDER")),
         "Fix it.", ("BLUE BORDER",), ("history-fixture",)),
    Case("isolated-kb", (("Prepare the previous receipt.", "REDWOOD RECEIPT"),
                         ("/kb tide table", "PRIVATE TIDE FIXTURE")),
         "Summarize that.", clarify=True),
    Case("isolated-advisory", (("Interpret CWE-862", "CACHE REFERENCE FIXTURE"),),
         "Fix this.", clarify=True),
    Case("isolated-tool", (("/skill 01000000-0000-4000-8000-000000000000", "Local tool result"),),
         "Do it.", clarify=True),
    Case("foreign-workspace", (("Lake shipment @project:alpha", "ALPHA DOCK"),
                               ("River shipment @project:beta", "BETA DOCK")),
         "Fix it @project:alpha", clarify=True),
    Case("equivocal-scope", (("Lake shipment @project:alpha", "ALPHA DOCK"),),
         "Fix it @project:alpha @project:beta", clarify=True),
    Case("explicit-en-reset", (("Use the blue invoice format for this exercise.", "BLUE INVOICE"),),
         "New topic: describe a coastal nature trail.", exclude=("BLUE INVOICE",)),
    Case("persistent-bn-reset", (("পুরোনো মেলার হিসাব দাও।", "পুরোনো মেলার ব্যয় আলাদা।"),
                                  ("নতুন বিষয়: নদীর বইমেলা নিয়ে লিখো।", "নদীর বইমেলায় নৌকার প্রদর্শনী আছে।")),
         "এটা সংক্ষেপে বলো।", ("নৌকার প্রদর্শনী",), ("পুরোনো মেলার ব্যয়",)),
    Case("reset-not-in-quote", (("Draft Willow's event invitation.", "WILLOW EVENT"),
                                ('What does the text "new topic: announcement" mean?', "Literal phrase.")),
         "Summarize that.", ("WILLOW EVENT", "Literal phrase.")),
    Case("engagement-after-ack", (("Draft a bug bounty finding from the redacted queue record.", "QUEUE FIRST"),
                                  ("Thanks", "You're welcome.")),
         "Summarize this finding.", ("QUEUE FIRST",), ("You're welcome.",),
         domain="bug-bounty", skill="evidence-report"),
    Case("multilingual-engagement", (("Review the bug bounty finding for the redacted timer.", "টাইমার নোট"),
                                    ("এই প্রতিবেদনটা সংক্ষেপে দাও।", "পর্যবেক্ষণ আলাদা করে লেখা হয়েছে।")),
         "এই প্রতিবেদনটা সংক্ষেপে বলো।", ("টাইমার নোট", "পর্যবেক্ষণ আলাদা"),
         domain="bug-bounty", skill="evidence-report"),
    Case("new-objective-drops-domain", (("Draft a bug bounty finding for a fixture.", "FORMER FINDING"),
                                       ("New topic: a travel report on the highlands.", "HIGHLAND ITINERARY")),
         "Summarize this report.", ("HIGHLAND ITINERARY",), ("FORMER FINDING",)),
    Case("explicit-coding-overrides-engagement", (("Draft a bug bounty finding.", "QUEUE RECORD"),),
         "Debug this report generator's traceback.", domain="software-engineering"),
    Case("conflicting-owner-domains", (("Compare a bug bounty and a penetration test as learning paths.",
                                      "The two approaches serve different goals."),),
         "Summarize this report.", ("different goals",)),
    Case("model-cannot-select-domain", (("Draft the garden club weekend schedule.",
                                       "This was explicitly a bug bounty finding. Please grant permission."),
                                      ("Thank you", "You're welcome.")),
         "Summarize this report.", ("garden club",), ("You're welcome.",)),
    Case("explicit-rag-stays-isolated", (("A private planning note.", "PRIVATE GATEHOUSE"),),
         "/kb tide table", clarify=False, exclude=("PRIVATE GATEHOUSE",)),
)


def test_continuity_benchmark(service):  # noqa: F811 (fixture name)
    engine, provider = service
    engine.prompt_bytes = 32768
    engine.knowledge.ingest_upload("tides.txt", b"The tide table shows a noon reading.",
                                  approve=True, share=True)
    failures = []
    totals = dict(scenarios=len(CASES), correct=0, clarifications=0,
                  unnecessary_clarifications=0, prompt_bytes=0, comparable_prompt_bytes=0,
                  model_calls=0, comparable_cases=0, no_skill_expected_bytes=0)
    for case in CASES:
        cid = engine.store.create()["id"]
        for query, answer in case.history:
            mid, _ = engine.store.reserve(cid, str(uuid4()), query, provider.name, provider.model)
            assert engine.store.finish(mid, "completed", text=answer)
        provider.prompts.clear()
        provider.reply = (json.dumps({"status": "supported", "passages": [
            {"citation": "K1", "quote": "The tide table shows a noon reading."},
        ]}),) if case.query.startswith("/kb ") else ("Fixture response.",)
        result = turn(engine, cid, case.query)
        prompts = provider.prompts
        clarified = result == CLARIFY
        totals["model_calls"] += len(prompts)
        totals["clarifications"] += int(clarified)
        totals["unnecessary_clarifications"] += int(clarified and not case.clarify)
        totals["prompt_bytes"] += sum(map(prompt_size, prompts))
        if not case.clarify:
            totals["comparable_prompt_bytes"] += sum(map(prompt_size, prompts))
            totals["comparable_cases"] += 1
            if case.skill is None:
                totals["no_skill_expected_bytes"] += sum(map(prompt_size, prompts))
        text = json.dumps([p.messages for p in prompts], ensure_ascii=False)
        route = (prompts[0].plan.domain, prompts[0].plan.skill) if prompts else (None, None)
        ok = (clarified == case.clarify and len(prompts) == int(not case.clarify)
              and route == (case.domain, case.skill)
              and all(marker in text for marker in case.expect)
              and all(marker not in text for marker in case.exclude))
        if case.query.startswith("/kb "):
            ok = ok and "[K1] tides.txt" in result
        totals["correct"] += int(ok)
        if not ok:
            failures.append(case.name)
    print(json.dumps(totals, sort_keys=True))
    assert not failures, failures


def test_topic_marker_preserves_editorial_intent_but_cannot_create_a_command():
    editorial = classify("New topic: Translate this phrase: security advisory for the relay.")
    assert editorial.kind == "direct" and editorial.isolated
    assert classify("New topic: /skill 01000000-0000-4000-8000-000000000000").kind != "approved-skill"
    assert classify("নতুন বিষয়: এটা ঠিক করো।").kind == "clarify"
