"""Compare the original five notes and expanded set in disposable local indexes."""
import json
from hashlib import sha256
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.parse import urlsplit

from app.conversation.knowledge import Knowledge
from app.conversation.store import Store

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE / "config/knowledge-packs"
# Independent questions. Each positive must retain its manifest fact and source.
QUESTIONS = {
    "When does closing call close during exception unwinding?": "cleanup",
    "How should sqlite3 bind named parameters?": "binding",
    "What keeps a traceback file usable during a hang?": "hangs",
    "Which MCP request reads resource content by URI?": "resources",
    "How can an agent restrict forwarded history during a handoff?": "handoffs",
    "Does unittest cleanup run if setUp fails?": "fixture",
    "Where should I patch an imported function in tests?": "mock",
    "Why do child and root handlers print duplicate messages?": "logging",
    "Which socket function resolves IPv4 and IPv6 addresses?": "resolver",
    "How do I replace a Linux file atomically?": "rename",
    "How can I invalidate cached results after source changes?": "cache",
    "How do two dataclass instances avoid sharing a list?": "state",
    "Why bound untrusted input bytes before decoding JSON?": "limits",
    "How should a TLS client check the service name?": "tls",
    "Do JavaScript listeners start in registration order?": "events",
    "How can TypeScript check for missing variants in a switch?": "union",
    "What stops duplicate log messages from ancestor handlers?": "logging",
    "What does AF_UNSPEC mean for network resolution?": "resolver",
    "Which decorator settings bound memory for a growing key space?": "cache",
    "What narrows a TypeScript discriminated union?": "union",
    "MCP রিসোর্স URI": "resources",
    "Kubernetes pod eviction thresholds": None,
    "PostgreSQL vacuum schedule": None,
    "Rust ownership lifetimes": None,
    "Redis sentinel quorum": None,
}


def evaluate(notes):
    with TemporaryDirectory() as scratch:
        db = Path(scratch) / "pilot.db"
        kb = Knowledge(Store(db).tx, embedder=None)
        for note in notes:
            assert urlsplit(note["url"]).hostname in {
                "docs.python.org", "nodejs.org", "www.typescriptlang.org",
                "openai.github.io", "modelcontextprotocol.io",
            }
            path = Path(scratch) / note["file"]
            assert path.parent == Path(scratch) and path.suffix == ".md"
            path.write_text("# Prior revision\nObsoleteMarker " + path.stem)
            kb.ingest(path, approve=True, version="retired")
            assert kb.search("ObsoleteMarker")
            path.write_bytes((ROOT / path.name).read_bytes())
            raw = path.read_bytes()
            assert sha256(raw).hexdigest() == note["sha256"]
            assert all(note[k] in raw.decode() for k in ("url", "version", "license", "attribution", "fact"))
            kb.ingest(path, approve=True, replace=True, version=note["version"], url=note["url"])
        assert len(kb.list()) == len(notes)
        for note in notes:
            matches = kb.search(note["query"])
            assert matches and matches[0]["name"] == note["file"], note["query"]
            assert note["fact"] in matches[0]["body"]
        assert all(kb.context(q) == "[]" for q in QUESTIONS)
        for note in notes:
            kb.ingest(Path(scratch) / note["file"], approve=True, share=True, replace=True,
                      version=note["version"], url=note["url"])
        kb = Knowledge(Store(db).tx, embedder=None)
        assert not kb.search("ObsoleteMarker") and kb.context("ObsoleteMarker") == "[]"
        hits = packed = correct = absent = size = 0
        times = []
        for query, label in QUESTIONS.items():
            start = perf_counter()
            rows = kb.search(query)
            payload = kb.context(query)
            times.append(1000 * (perf_counter() - start))
            size += len(payload.encode())
            evidence = json.loads(payload)
            assert len({r["body"] for r in rows}) == len(rows)
            for i, row in enumerate(evidence, 1):
                source = next(n for n in notes if n["url"] == row["url"])
                assert source["file"] == row["name"]
                assert row["version"] == source["version"] and row["citation"] == f"K{i}"
                assert row["body"] in (ROOT / source["file"]).read_text()
            if label is None:
                absent += int(not rows and not evidence)
                continue
            expected = label + ".md"
            hits += any(r["name"] == expected for r in rows)
            packed += any(r["name"] == expected for r in evidence)
            if rows and evidence and rows[0]["name"] == evidence[0]["name"] == expected:
                note = next(n for n in notes if n["file"] == expected)
                correct += note["fact"] in evidence[0]["body"]
            else:
                print("Miss", label, rows[0]["name"] if rows else "-")
        print(len(notes), "notes. Found, packed, first with fact, empty negatives, bytes, median ms",
              hits, packed, correct, absent, size, round(median(times), 2))
        return hits, packed, correct, absent


if __name__ == "__main__":
    catalog = json.loads((BASE / "docs/knowledge-pilot/manifest.json").read_text())
    assert len({n["sha256"] for n in catalog}) == len(catalog) == 16
    assert evaluate(catalog[:5]) == (6, 6, 6, 4)
    assert evaluate(catalog) == (21, 21, 21, 4)
