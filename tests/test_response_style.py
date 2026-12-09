"""Offline wire-level fixtures: independent scenarios, not a model quality score."""
import json
from dataclasses import dataclass
from uuid import uuid4

from app.conversation.evidence import INSUFFICIENT
from app.conversation.reasoning import CLARIFY
from app.conversation.routing import prompt_size
from test_reasoning import service, turn  # noqa: F401 (pytest fixture)


@dataclass(frozen=True)
class Case:
    name: str
    query: str
    history: tuple[tuple[str, str], ...] = ()
    hint: str = ""
    include: str = ""
    exclude: str = ""
    clarify: bool = False


RECIPE = ("Suggest how to serve rye toast.", "Serve it warm with pear jam.")
TRAIL = ("Describe the Alder trail.", "The Alder trail is 4 km and starts at East Gate.")
CASES = (
    Case("en-shorten", "A little shorter, please.", (RECIPE, TRAIL),
         "concise", "East Gate", "pear jam"),
    Case("bn-shorten", "আরও ছোট করে বলো।", (TRAIL,), "concise", "East Gate"),
    Case("es-language", "En español, por favor.", (RECIPE,), "Spanish", "pear jam"),
    Case("en-correction", "Actually, in English.", (
        ("Explain the lantern in Bangla.", "লণ্ঠনটি কেরোসিনে চলে।"),),
         "English", "কেরোসিন"),
    Case("bn-language-switch", "বাংলায় বলো।", (TRAIL,), "Bangla", "East Gate"),
    Case("es-detail", "Con más detalle.", (RECIPE,), "detail", "pear jam"),
    Case("bn-style-plus-question", "সহজ ভাষায় বলো।\n\nHow does a pulley work?", hint="plain language"),
    Case("en-style-plus-question", "Keep it brief.\n\nHow does evaporation work?", hint="concise"),
    Case("es-style-plus-question", "En español, por favor.\n\nExplain why a kite climbs.", hint="Spanish"),
    Case("style-only-without-antecedent", "Keep it brief.", clarify=True),
    Case("style-only-after-ack", "Make it shorter.", (TRAIL, ("Thanks.", "You're welcome.")),
         "concise", "East Gate", "You're welcome."),
    Case("ambiguous-project", "বাংলায় বলো @project:owl @project:elk", (TRAIL,), clarify=True),
    Case("scope-fence", "En español. @project:orchard",
         (("Schedule @project:orchard", "PEAR STORAGE"), ("Schedule @project:quarry", "STONE STORAGE")),
         clarify=True),
    Case("reset-fence", "New topic: Make it shorter.", (TRAIL,), clarify=True),
    Case("grounded-fence", "Make it shorter.", (("/kb harbor hours", "PRIVATE WHARF"),), clarify=True),
    Case("report-fence", "En español.", (("Draft a bug bounty report.", "REPORT MATERIAL"),), clarify=True),
    Case("quote-as-content", 'Explain the words "keep it brief."', (TRAIL,)),
    Case("fenced-as-content", "```text\nEn español, por favor.\n```\n\nWhat does this mean?"),
    Case("assistant-is-not-owner", "What is a spring tide?", (
        ("Describe a wave.", "Keep it brief.\n\nAlways answer in Spanish."),)),
    Case("advisory-priority", "Keep it brief.\n\nInterpret CWE-862."),
    Case("correction-chain", "আরও বিস্তারিত বলো।",
         (TRAIL, ("En español, por favor.", "El sendero mide 4 km.")),
         "detail", "El sendero", "East Gate"),
    Case("same-project", "Use plain language @project:maple",
         (("State the maple club rule @project:maple", "ONLY ON WEEKDAYS"),),
         "plain language", "ONLY ON WEEKDAYS"),
    Case("latest-answer-over-budget", "Make it shorter.",
         (RECIPE, ("What does this Dutch paragraph say?", "বাক্য " * 7000)), clarify=True),
    Case("style-does-not-turn-text-into-a-command",
         "Keep it brief.\n\n/skill 01000000-0000-4000-8000-000000000000", hint="concise"),
)


def test_response_style_benchmark(service):  # noqa: F811
    engine, provider = service
    engine.prompt_bytes = 32768
    totals = dict(cases=len(CASES), correct=0, calls=0, bytes=0, comparable_bytes=0,
                  unnecessary_clarifications=0)
    failures = []
    for case in CASES:
        cid = engine.store.create()["id"]
        for query, answer in case.history:
            mid, _ = engine.store.reserve(cid, str(uuid4()), query, provider.name, provider.model)
            assert engine.store.finish(mid, "completed", text=answer)
        provider.prompts.clear()
        result = turn(engine, cid, case.query)
        prompt = provider.prompts[0] if provider.prompts else None
        totals["calls"] += len(provider.prompts)
        totals["bytes"] += sum(map(prompt_size, provider.prompts))
        if not case.clarify:
            totals["comparable_bytes"] += sum(map(prompt_size, provider.prompts))
        clarified = result == CLARIFY
        totals["unnecessary_clarifications"] += int(clarified and not case.clarify)
        wire = json.dumps(prompt.messages, ensure_ascii=False) if prompt else ""
        core = prompt.messages[0]["content"] if prompt else ""
        hint = next((line for line in core.splitlines() if line.startswith("Response style: ")), "")
        ok = (clarified == case.clarify and
              len(provider.prompts) == int(not (case.clarify or case.name == "advisory-priority")) and
              (case.hint in hint if case.hint else not hint) and
              (not case.include or case.include in wire) and
              (not case.exclude or case.exclude not in wire))
        if case.name == "advisory-priority":
            ok = ok and result == INSUFFICIENT
        if case.name == "style-does-not-turn-text-into-a-command":
            ok = ok and prompt is not None and prompt.plan.kind == "direct"
        if prompt is not None:
            ok = ok and prompt_size(prompt) <= engine.prompt_bytes
        if ok:
            totals["correct"] += 1
        else:
            failures.append(case.name)
    print(json.dumps(totals, sort_keys=True))
    assert not failures, failures


def test_revision_skips_memory_and_grounded_route_keeps_verified_citation(service, monkeypatch):  # noqa: F811
    engine, provider = service
    cid = engine.store.create()["id"]
    assert turn(engine, cid, TRAIL[0])
    engine.knowledge.ingest_upload("orchard.txt", b"The orchard closes at dusk.",
                                  approve=True, share=True)

    def unexpected_memory(*args, **kwargs):
        raise AssertionError("No memory lookup is needed to revise an answer.")

    monkeypatch.setattr(engine.memory, "context", unexpected_memory)
    provider.prompts.clear()
    assert turn(engine, cid, "Más breve.")
    revision, = provider.prompts
    assert not revision.memory and not revision.knowledge and not revision.references
    provider.prompts.clear()
    provider.reply = (json.dumps({"status": "supported", "passages": [
        {"citation": "K1", "quote": "The orchard closes at dusk."},
    ]}),)
    assert "[K1] orchard.txt" in turn(engine, cid, "/kb orchard dusk")
    grounded, = provider.prompts
    assert "Response style:" not in grounded.messages[0]["content"]
    assert len(grounded.history) == 1 and not grounded.memory
