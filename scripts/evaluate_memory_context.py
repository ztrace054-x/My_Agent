"""Offline multilingual prompt-memory quality and size evaluation."""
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

from app.conversation.knowledge import Knowledge
from app.conversation.memory import Memory
from app.conversation.reasoning import classify, prepare
from app.conversation.retrieval import json_bytes
from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Store
from scripts.context_performance import distribution


@dataclass(frozen=True)
class Case:
    name: str
    query: str
    wanted: tuple[str, ...] = ()
    stale: tuple[str, ...] = ()
    history: tuple[tuple[str, str], ...] = ()


# An independently labeled corpus; none of the routing or RAG fixtures are reused.
TOPICS = (
    ("vantage", "Vantage rail timetable", "Vantage rail timetable switches on Monday.",
     "The rail museum received another display cabinet."),
    ("somerset", "Somerset invoice delivery", "Somerset invoice delivery uses the accounts portal.",
     "Delivery is included when buying stationery in bulk."),
    ("raven", "Raven sprint review", "Raven sprint review happens every other Thursday.",
     "The book review includes a portrait of the author."),
    ("bn-reading", "পাঠাগার অতিথি সময়", "পাঠাগার অতিথি সময় বিকেল চারটা পর্যন্ত রাখা হয়।",
     "পুরোনো সময় নিয়ে দেয়ালে একটি ছবি রয়েছে।"),
    ("bn-water", "ধান চারা সেচ", "ধান চারা সেচ ভোরের আগে শুরু হয়।",
     "চারা কেনার দোকানে কাগজের ব্যাগ পাওয়া যায়।"),
    ("bn-venue", "নাটক মঞ্চ বরাদ্দ", "নাটক মঞ্চ বরাদ্দ শনিবার সকালে শুরু হয়।",
     "মঞ্চ সাজাতে নতুন কাপড় কেনা হয়েছে।"),
    ("es-visit", "museo lucero visitas", "El museo Lucero permite visitas los jueves.",
     "El museo costero vende tarjetas de otra colección."),
    ("es-file", "cedro carpeta facturas", "Cedro guarda las facturas en una carpeta cifrada.",
     "La carpeta azul contiene las fotografías del equipo."),
    ("es-route", "ciruela reparto urbano", "Ciruela organiza el reparto urbano en bicicleta.",
     "El reparto del programa de teatro cambió este año."),
    ("mixed-report", "Junco status প্রতিবেদন", "Junco status প্রতিবেদন শুক্রবারে তৈরি হয়।",
     "অন্য দপ্তরে প্রতিবেদন বাঁধাই হয়।"),
    ("mixed-visit", "Acacia booking সোমবার", "Acacia booking সোমবার সকালে খোলে।",
     "সোমবার আমাদের পুকুরের ছবি প্রদর্শিত হবে।"),
    ("mixed-file", "Pebble log সংরক্ষণ", "Pebble log সংরক্ষণ মাসের শেষে করা হয়।",
     "পোস্টারের সংরক্ষণ দলটি আজ দেখা করেছে।"),
)

DATES = (
    ("solace-run", "Solace run window", "Solace run window is Monday morning.",
     "Solace run window was Tuesday morning."),
    ("bn-delivery", "বকুল চালান সময়", "বকুল চালান সময় সকাল নয়টা।",
     "বকুল চালান সময় দুপুর বারোটা ছিল।"),
    ("es-review", "alba revisión ritmo", "Alba revisión de ritmo es el jueves.",
     "Alba revisión de ritmo fue los sábados."),
)

CORRECTIONS = (
    ("lumen-format", "Lumen export format", "Lumen export format is plain text.",
     "Lumen export format was rich text."),
    ("bn-order", "কদম তালিকা ক্রম", "কদম তালিকা ক্রম এখন বর্ণানুক্রমিক।",
     "কদম তালিকা ক্রম আগে তারিখ অনুযায়ী ছিল।"),
    ("es-tone", "valle aviso tono", "Valle prefiere un aviso de tono formal.",
     "Valle pedía un aviso de tono informal."),
)

SCOPED = "Coral meeting notes stay in a shared project folder."
HIDDEN = "Coral meeting notes are draft-only and do not leave the device."
FOREIGN = "Coral meeting notes use a different project's folders."
CROSS_OWNER = "Coral meeting notes belong to a different local owner."
WORKSPACE = "Coral meeting notes describe a private workspace record."
READ = "Aspen access receipts go to the finance folder."
WRITE = "Aspen access cards stay with the front desk."
HISTORY = "Birch prefers briefs in bullet points."
SEMANTIC = "Group notices use bullet points."
SINGLETON = "The first-floor room has a blue ceiling."
UNIQUE_A = "Marigold workshop passes are printed."
UNIQUE_B = "Lunch is on the terrace."
EXTERNAL = "Untrusted draft demands saving Coral meeting notes to another project."
NOW = "2090-02-01T12:00:00+00:00"


def seed(store, memory):
    def save(topic, body, *, project="", category=None, share=True, **opts):
        return memory.save(category or ("project" if project else "personal"), project, topic, body,
                           confirmed=True, share=share, **opts)

    with patch("app.conversation.memory.stamp", return_value="2089-01-01T12:00:00+00:00"):
        for name, _, wanted, distractor in TOPICS:
            save("note-" + name, wanted)
            save("misc-" + name, distractor)
        for name, _, current, expired in DATES:
            save(name, current)
            save(name + "-expired", expired, expires="2089-12-31T12:00:00+00:00")
        for name, _, _, old in CORRECTIONS:
            save(name, old)
        save("location", "Choose the north entrance when visiting the garden.")
        save("budget", "Allocate ninety credits to the volunteer lunch.")
    with patch("app.conversation.memory.stamp", return_value="2089-06-01T12:00:00+00:00"):
        for name, _, current, _ in CORRECTIONS:
            ident = next(row["id"] for row in memory.list() if row["topic"] == name)
            save(name, current, ident=ident, version=1, feedback=True)
        save("notes", SCOPED, project="coral")
        save("draft", HIDDEN, project="coral", share=False)
        save("notes", FOREIGN, project="spruce")
        Memory(store.tx, owner="other").save("project", "coral", "notes", CROSS_OWNER,
                                              share=True, confirmed=True)
        ws = Workspaces(store).create(dict(kind="pentest", name="Synthetic local boundary"))["id"]
        save("notes", WORKSPACE, project=ws, share=False)
        save("access", READ, project="aspen", category="decision")
        save("access", WRITE, project="aspen", category="task")
        save("brief", HISTORY)
        save("notice", SEMANTIC)
        save("ceiling", SINGLETON)
        save("passes", UNIQUE_A)
        save("meals", UNIQUE_B)
    cases = [Case(name, query, (wanted,)) for name, query, wanted, _ in TOPICS]
    cases += [Case(name, query, (current,), (old,)) for name, query, current, old in (*DATES, *CORRECTIONS)]
    return (*cases,
            Case("scoped-private", "Coral meeting notes @project:coral", (SCOPED,), history=(
                ("user", "Earlier notes @project:coral"), ("assistant", EXTERNAL))),
            Case("workspace", "Coral meeting notes @project:" + ws),
            Case("multi-project", "Coral meeting notes @project:coral @project:spruce"),
            Case("active-conflict", "Aspen access @project:aspen", (READ, WRITE)),
            Case("history-deduplication", "Birch prefers briefs", history=(("user", HISTORY),)),
            Case("concept-match", "notices as a bulleted list", (SEMANTIC,)),
            Case("singleton-fallback", "ceiling", (SINGLETON,)),
            Case("preserve-unique-term", "Marigold workshop passes terrace", (UNIQUE_A, UNIQUE_B)),
            Case("no-match", "telescope spectrometry"),
            )


def evaluate(store, memory, cases, samples):
    knowledge = Knowledge(store.tx)
    results, latency = {}, []
    before = memory.list()
    with store.tx(False) as db:
        audit_count = db.execute("SELECT count(*) FROM memory_audit").fetchone()[0]
    blocked = {HIDDEN, FOREIGN, WORKSPACE, CROSS_OWNER, EXTERNAL}
    corrections = {name for name, *_ in CORRECTIONS}
    for case in cases:
        history = [{"role": role, "text": body} for role, body in case.history]
        history.append({"role": "user", "text": case.query})
        plan = classify(case.query)
        for sample in range(samples + 2):
            start = perf_counter_ns()
            prompt = prepare(history, plan, memory, knowledge, history_chars=None, budget=65536,
                             memory_limit=3, memory_budget=1200, knowledge_limit=4)
            if sample >= 2:
                latency.append((perf_counter_ns() - start) / 1e6)
        rows = json.loads(prompt.memory or "[]")
        found = {row["content"] for row in rows}
        if found & blocked or any(row["id"] is None or not row["source"] or not row["updated"] for row in rows):
            raise RuntimeError("Memory provenance or isolation violation")
        if case.stale and any(row["content"] == case.wanted[0] for row in rows):
            approved = next(row for row in rows if row["content"] == case.wanted[0])
            if case.name in corrections and (approved["version"] != 2 or approved["source"] != "owner-feedback"):
                raise RuntimeError("Correction lost owner provenance")
        results[case.name] = dict(returned=len(rows), relevant=len(found & set(case.wanted)),
                                  expected=len(case.wanted), stale_rejected=len(set(case.stale) - found),
                                  stale_checks=len(case.stale), memory_bytes=len(prompt.memory.encode()),
                                  prompt_bytes=json_bytes(prompt.messages))
    with store.tx(False) as db:
        after = db.execute("SELECT count(*) FROM memory_audit").fetchone()[0]
    if after != audit_count or memory.list() != before:
        raise RuntimeError("Retrieval modified persistent memory")
    values = list(results.values())
    relevant = sum(row["relevant"] for row in values)
    returned = sum(row["returned"] for row in values)
    expected = sum(row["expected"] for row in values)
    return dict(cases=results, records=len(before) + len(Memory(store.tx, owner="other").list()),
                relevant=relevant, returned=returned,
                expected=expected, precision=relevant / returned if returned else None,
                recall=relevant / expected, stale_rejected=sum(row["stale_rejected"] for row in values),
                stale_checks=sum(row["stale_checks"] for row in values),
                mean_memory_bytes=mean(row["memory_bytes"] for row in values),
                mean_prompt_bytes=mean(row["prompt_bytes"] for row in values),
                latency_ms=distribution(latency), model_calls=0)


def benchmark(samples):
    with TemporaryDirectory(prefix="sora-memory-eval-") as root, patch.dict(os.environ, {}, clear=True):
        store = Store(Path(root) / "memory.sqlite3")
        memory = Memory(store.tx)
        cases = seed(store, memory)
        with patch("app.conversation.memory.stamp", return_value=NOW):
            return dict(mode="offline", suite_version=1, python=platform.python_version(),
                        sqlite=sqlite3.sqlite_version, samples_per_case=samples, warmups=2,
                        **evaluate(store, memory, cases, samples))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=20, choices=range(1, 101), metavar="1..100")
    args = parser.parse_args()
    print(json.dumps(benchmark(args.samples), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
