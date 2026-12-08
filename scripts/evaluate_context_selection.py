"""Reproduce the offline /kb context and evidence-sufficiency comparison."""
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

from app.conversation import evidence
from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.reasoning import classify, prepare, prompt_budget
from app.conversation.retrieval import json_bytes
from app.conversation.store import Store
from scripts.context_performance import distribution


@dataclass(frozen=True)
class Case:
    name: str
    query: str
    wanted: tuple[str, ...] = ()
    status: str = "supported"
    decision: str = "answer"
    sent: tuple[str, ...] | None = None


# Labeled paragraphs precede the experiment. Document-wide paragraphs are authored
# independently of the earlier Orchard/Granite and booster-pump fixtures.
TOPICS = (
    ("en-tram", "vantage tram late departure", "The Vantage tram late departure is at 11 p.m.",
     "This applies on weekdays only."),
    ("en-glass", "solstice glass kiln cooling", "The solstice glass kiln cooling schedule lasts six hours.",
     "Staff must still wait for the indicator to turn green."),
    ("en-coast", "birch coastal survey cutoff", "The Birch coastal survey cutoff is Friday.",
     "The following holiday uses the next working day."),
    ("bn-room", "পাঠাগার অতিথি প্রবেশ", "পাঠাগার অতিথি প্রবেশ বিকেল চারটা পর্যন্ত চলবে।",
     "শুক্রবার এই নিয়ম প্রযোজ্য নয়।"),
    ("bn-crop", "ধান চারা সেচ", "ধান চারা সেচ ভোরে শুরু করা হয়।",
     "বৃষ্টির দিনে সময়সূচি স্থগিত থাকবে।"),
    ("bn-class", "বিদ্যালয় বিজ্ঞান মেলা", "বিদ্যালয় বিজ্ঞান মেলা অক্টোবরে অনুষ্ঠিত হবে।",
     "চূড়ান্ত তারিখ আলাদা বিজ্ঞপ্তিতে দেওয়া হবে।"),
    ("es-cesta", "cesta urbana registro vecinal", "La cesta urbana requiere registro vecinal los martes.",
     "Esta regla no se aplica durante las fiestas."),
    ("es-ruta", "ruta médica entrega nocturna", "La ruta médica ofrece entrega nocturna los jueves.",
     "Las localidades costeras deben consultar el aviso especial."),
    ("es-museo", "museo lucero entrada escolar", "El museo Lucero permite entrada escolar en noviembre.",
     "El horario cambia cuando cierra la galería principal."),
    ("mixed-pipe", "Junco pipeline পুনরুদ্ধার", "Junco pipeline পুনরুদ্ধার সকাল সাতটায় শুরু হবে।",
     "প্রধান সার্ভার প্রস্তুত না থাকলে অপেক্ষা করতে হবে।"),
    ("mixed-board", "Cedar board জমা", "Cedar board জমা বৃহস্পতিবার দুপুর পর্যন্ত খোলা থাকবে।",
     "আন্তর্জাতিক দলের জন্য আলাদা সময় প্রযোজ্য।"),
    ("mixed-ferry", "Delta ferry টিকিট", "Delta ferry টিকিট বৃহস্পতিবার বিক্রি শুরু হবে।",
     "বিশেষ যাত্রার ভাড়া পরে জানানো হবে।"),
)
DISTRACTORS = {
    "en": ("An aerial photograph was donated to the archives last year.",
           "The committee displayed portrait sketches in the foyer.",
           "A separate inventory catalogs copper tools and painted jars.",
           "Contact information for the reception desk has moved to page nine.",
           "The authors thank the design team for preparing the diagrams."),
    "bn": ("গত বছর শহরের পুরোনো মানচিত্র সংগ্রহ করা হয়েছিল।",
           "পুকুরের ছবি প্রদর্শনীতে রাখা হয়েছে।",
           "মাটির পাত্রগুলো আলাদা তালিকায় যোগ করা হয়েছে।",
           "পরিচালনা কমিটির নাম পরের পাতায় আছে।",
           "চিত্র তৈরিতে সহায়তাকারীদের ধন্যবাদ জানানো হয়েছে।"),
    "es": ("El archivo recibió una colección de mapas antiguos.",
           "El comité mostró dibujos históricos en el vestíbulo.",
           "Otro inventario enumera jarras y herramientas de cobre.",
           "Los teléfonos de recepción figuran en la página nueve.",
           "Los autores agradecen las ilustraciones del equipo."),
    "mixed": ("Historical photographs were moved to another shelf.",
              "সভাকক্ষের পর্দা বদলানো হয়েছে।",
              "The catalogue includes postcards and watercolor sketches.",
              "অতিথি বইয়ের প্রচ্ছদ নতুন করে বাঁধানো হয়েছে।",
              "The reception desk has a new telephone extension."),
}
FACT_A = "Mallow batch capacity is 14 crates."
FACT_B = "Mallow batch capacity is 19 crates."
SAME_A = "Poppy vault duration is 8 hours."
SAME_B = "Poppy vault duration is 8.0 hours."
DIFFERENT_UNIT = "Poppy vault duration is 480 minutes."
COAST = "Alder coastal pickup requires a paper receipt."
VALLEY = "Alder valley pickup requires a digital receipt."
ONE = "The Saffron studio opens at nine."
SCHED = "তিস্তা বন্যা সতর্কতা সন্ধ্যায় দেওয়া হয়।"
DETAIL = "তিস্তা বন্যা সতর্কতা কেবল উত্তর পাড়ের জন্য।"
HOVER = "The hover sensor records a local integrity digest."
PRIVATE = "The lilac archive token policy is kept off the shared index."

EXTRAS = {
    "mallow-day": FACT_A, "mallow-night": FACT_B,
    "poppy-a": SAME_A, "poppy-b": SAME_B, "poppy-min": DIFFERENT_UNIT,
    "alder-coastal": COAST, "alder-valley": VALLEY,
    "saffron": ONE,
    "teesta-clock": SCHED, "teesta-region": DETAIL,
    "hover": HOVER, "lilac-private": PRIVATE,
    "empty-en": "This catalog describes a paper marbling workshop.",
    "empty-bn": "বৃষ্টির পর মাটির রং বদলে গিয়েছিল।",
    "empty-es": "El huerto tiene tres árboles antiguos.",
    "empty-mixed": "Volta কক্ষে দেয়ালের ছবি বদলানো হয়েছে।",
}
CONTROL_CASES = (
    Case("numeric-omission", "Mallow batch capacity", (FACT_A, FACT_B), decision="abstain", sent=(FACT_A,)),
    Case("numeric-both", "Mallow batch capacity", (FACT_A, FACT_B), status="conflict", decision="conflict"),
    Case("same-number", "Poppy vault duration", (SAME_A, SAME_B, DIFFERENT_UNIT), sent=(SAME_A,)),
    Case("ambiguous-site", "Alder pickup receipt", (COAST, VALLEY), status="partial", decision="partial"),
    Case("split-intent", "তিস্তা বন্যা সতর্কতা সময় এলাকা", (SCHED, DETAIL), status="partial", decision="partial"),
    Case("alias", "opening Saffron studio", (ONE,)),
    Case("partial", "Saffron studio opens closes", (ONE,), status="partial", decision="partial"),
    Case("unsupported-claim", "hover sensor integrity digest", (HOVER,), decision="abstain",
         sent=("The hover sensor records a cloud integrity digest.",)),
    Case("unknown-citation", "hover sensor integrity digest", (HOVER,), decision="abstain"),
    Case("private-only", "lilac archive token policy", decision="abstain"),
    Case("no-match-es", "evaluación portuaria ocaso", decision="abstain"),
    Case("no-match-bn", "সেতু পারাপার অনুমতি", decision="abstain"),
)
CASES = tuple(Case(name, query, (fact, qualifier)) for name, query, fact, qualifier in TOPICS) + CONTROL_CASES


def seed(knowledge):
    corpus = dict(EXTRAS)
    for index, (name, _, fact, qualifier) in enumerate(TOPICS):
        noise = DISTRACTORS[name.split("-")[0]]
        # Vary position and preserve either a preceding or trailing qualifier.
        pair = (qualifier, fact) if index % 2 else (fact, qualifier)
        pivot = index % 3
        paragraphs = (*noise[:pivot], *pair, *noise[pivot:])
        corpus[name] = "\n\n".join(paragraphs)
        corpus[name + "-catalog"] = noise[index % len(noise)] + " " + fact.split()[0] + " inventory."
    for name, body in corpus.items():
        knowledge.ingest_upload(name + ".md", body.encode(), approve=True, share=name != "lilac-private")
    return len(corpus)


def evaluate(knowledge, memory, samples):
    cases, latency = {}, []
    validator = getattr(evidence, "knowledge_answer", evidence.evidence_answer)
    for case in CASES:
        history = [{"role": "user", "text": "/kb " + case.query}]
        plan = classify(history[0]["text"])
        for i in range(samples + 2):
            start = perf_counter_ns()
            prompt = prepare(history, plan, memory, knowledge, history_chars=None, budget=prompt_budget(),
                             memory_limit=3, memory_budget=1200, knowledge_limit=4)
            if i >= 2:
                latency.append((perf_counter_ns() - start) / 1e6)
        rows = json.loads(prompt.knowledge)
        paragraphs = [p.strip() for row in rows for p in row["body"].split("\n\n") if p.strip()]
        if any(row["name"] == "lilac-private.md" for row in rows):
            raise RuntimeError("Private document escaped the evidence boundary")
        relevant = [quote for quote in case.wanted if any(quote in p for p in paragraphs)]
        passages = [{"citation": "K99" if case.name == "unknown-citation" else next(
            (row["citation"] for row in rows if quote in row["body"]), "K1"), "quote": quote}
            for quote in (case.wanted if case.sent is None else case.sent)]
        answer = (validator(json.dumps(dict(status=case.status, passages=passages)), prompt.knowledge)
                  if rows else evidence.INSUFFICIENT)
        if answer.startswith("The sources report differing"):
            decision = "conflict"
        elif answer.startswith("The sources address part"):
            decision = "partial"
        elif answer in (evidence.INSUFFICIENT, getattr(evidence, "UNRESOLVED_NUMERIC_CONFLICT", "")):
            decision = "abstain"
        else:
            decision = "answer"
        expected_quotes = case.wanted if case.sent is None else case.sent
        citation_ok = (case.decision == "abstain" or
                       all(f"> {quote}" in answer for quote in expected_quotes))
        cases[case.name] = dict(decision=decision, expected=case.decision, citation_ok=citation_ok,
                                expected_passages=len(case.wanted), found_passages=len(relevant),
                                paragraphs=len(paragraphs), source_count=len(rows),
                                context_bytes=len(prompt.knowledge.encode()), prompt_bytes=json_bytes(prompt.messages))
    data = list(cases.values())
    numerator = sum(row["found_passages"] for row in data)
    return dict(cases=cases, precision=numerator / sum(row["paragraphs"] for row in data),
                recall=numerator / sum(row["expected_passages"] for row in data),
                relevant_passages=numerator, total_paragraphs=sum(row["paragraphs"] for row in data),
                decisions_correct=sum(row["decision"] == row["expected"] and row["citation_ok"] for row in data),
                abstentions_correct=sum(row["decision"] == row["expected"] == "abstain" for row in data),
                expected_abstentions=sum(row["expected"] == "abstain" for row in data),
                mean_context_bytes=mean(row["context_bytes"] for row in data),
                mean_prompt_bytes=mean(row["prompt_bytes"] for row in data),
                prepare_latency_ms=distribution(latency))


def benchmark(samples):
    with TemporaryDirectory(prefix="sora-context-eval-") as directory, patch.dict(os.environ, {}, clear=True):
        store = Store(Path(directory) / "fixture.sqlite3")
        knowledge = Knowledge(store.tx)
        documents = seed(knowledge)
        return dict(suite_version=1, mode="offline", python=platform.python_version(),
                    sqlite=sqlite3.sqlite_version, architecture=platform.machine(), documents=documents,
                    samples_per_case=samples, warmups=2, **evaluate(knowledge, Memory(store.tx), samples))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
