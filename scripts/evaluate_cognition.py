"""Offline, disposable evaluation. Run with python -m scripts.evaluate_cognition dev."""
import argparse
import json
import resource
import statistics
import tempfile
import time
from pathlib import Path

from app.conversation import knowledge_packs
from app.conversation.knowledge import Knowledge
from app.conversation.store import Store

ROOT = Path(__file__).resolve().parents[1]


def evaluate(split, baseline):
    fixture = ROOT / "tests/fixtures/cognition" / (split + ".tsv")
    entries = knowledge_packs.catalog()
    if baseline:
        manifest = json.loads((ROOT / "docs/knowledge-pilot/manifest.json").read_text())
        entries = {n["file"][:-3]: entries[n["file"][:-3]] for n in manifest}
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "test.db"
        kb = Knowledge(Store(db).tx, embedder=None)
        started = time.perf_counter()
        ids = {kb.ingest_pack(key, approve=True, share=True): key for key in entries}
        ingest = time.perf_counter() - started
        chunks = {}
        with kb.tx(False) as conn:
            for row in conn.execute("SELECT id,document,body FROM knowledge_chunks"):
                chunks[row["id"]] = (row["document"], row["body"])
        hits = first = negatives = absent = positives = multi = combined = 0
        cited = size = relevant = candidate_hits = 0
        times = []
        for line in fixture.read_text().splitlines():
            label, question = line.split("\t")
            required = set(label.split(",")) if label != "-" else set()
            candidates = kb.search(question, shared=True)
            if required and required.issubset({ids[row["document"]] for row in candidates}):
                candidate_hits += 1
            t = time.perf_counter()
            payload = kb.context(question)
            times.append((time.perf_counter() - t) * 1000)
            size += len(payload.encode())
            evidence = json.loads(payload)
            packed = []
            for i, row in enumerate(evidence, 1):
                key = ids[row["document"]]
                source = entries[key]
                document, text = chunks[row["chunk_id"]]
                assert document == row["document"] and row["body"] in text
                assert row["url"] == source["url"] and row["citation"] == f"K{i}"
                assert row["version"] == knowledge_packs.indexed_version(source)
                packed.append(key)
                cited += 1
                relevant += key in required
            if not required:
                negatives += 1
                absent += not packed
            else:
                positives += 1
                first += bool(packed and packed[0] in required)
                hits += required.issubset(packed)
                if len(required) > 1:
                    multi += 1
                    combined += required.issubset(packed)
            if split == "dev" and (not required.issubset(packed) or set(packed) - required):
                print(label, packed)
        print(split, len(ids), "indexed in ms", round(ingest*1000), "db bytes", db.stat().st_size,
              "peak RSS KiB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
              "median ms", round(statistics.median(times), 2), "bytes", size,
              "top", first, "all candidates", candidate_hits, "complete", hits, "/", positives,
              "multi", combined, "/", multi,
              "empty", absent, "/", negatives, "relevant", relevant, "/", cited)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=("dev", "heldout"))
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    evaluate(args.split, args.baseline)
