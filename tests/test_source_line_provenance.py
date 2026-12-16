"""Absolute source lines are derived locally, never supplied by a provider."""
from hashlib import sha256
import json
import re
from types import SimpleNamespace
from uuid import UUID

import pytest

from test_final_acceptance import service, submit


def reply(wire, quote):
    wire.chunks = (json.dumps({"status": "supported", "passages": [
        {"citation": "K1", "quote": quote, "line_start": 999},
    ]}),)


@pytest.mark.parametrize(("name", "prefix", "quote", "newline"), [
    ("delivery.py", "\n# Delivery requirement: include exactly 500\n", "def eligible(total):\n\treturn total > 500", "\r\n"),
    ("interval.js", "\n// Café settings\n\n", "function windowEnd(start, length) {\n  return start + length + 1;\n}", "\n"),
    ("empty.ts", "\n// Use an empty result on empty input\n", "function empty(items: string[]) {\n  return items.length === 0;\n}", "\r\n"),
])
def test_source_provenance_uses_original_lines_and_digest(service, tmp_path, monkeypatch, name, prefix, quote, newline):
    client, engine, wire = service
    path = tmp_path / name
    raw = (prefix + quote + "\n").replace("\n", newline).encode("utf-8")
    path.write_bytes(raw)
    # Deliberately reproduce the exact UUID substring seen in post-merge CI.
    ident = UUID("8c85bbf6-b999-42f1-95f9-7d44fcc3bf92")
    monkeypatch.setattr("app.conversation.knowledge.uuid", SimpleNamespace(uuid4=lambda: ident))
    engine.knowledge.ingest(path, approve=True, share=True, version="reviewed-v1")
    reply(wire, quote)
    query = {".py": "eligible total", ".js": "windowEnd length", ".ts": "empty items"}[path.suffix]
    answer = submit(client, "/kb " + query)[2]
    first = prefix.count("\n") + 1
    last = first + quote.count("\n")
    assert f"{name} · reviewed-v1" in answer
    assert re.findall(r" · source lines (\d+)–(\d+)(?= ·|$)", answer) == [(str(first), str(last))]
    assert sha256(raw).hexdigest() in answer and str(ident) in answer
    assert quote in answer


def test_duplicate_quote_and_legacy_rows_keep_chunk_references(service, tmp_path):
    client, engine, wire = service
    path = tmp_path / "replication.py"
    quote = "retry_count = 3"
    path.write_text(quote + "\n# different occurrence\n" + quote + "\n", encoding="utf-8")
    doc = engine.knowledge.ingest(path, approve=True, share=True, version="v1")
    reply(wire, quote)
    answer = submit(client, "/kb retry_count")[2]
    assert "chunk" in answer and "source lines" not in answer
    assert sha256(path.read_bytes()).hexdigest() in answer
    # Simulate a previously indexed row not derived from current source bytes.
    with engine.store.tx() as db:
        db.execute("UPDATE knowledge_chunks SET source_line_start=NULL WHERE document=?", (doc,))
    answer = submit(client, "/kb retry_count")[2]
    assert "chunk" in answer and "source lines" not in answer and "SHA-256" not in answer


def test_unchanged_sqlite_upgrade_and_explicit_replacement(tmp_path):
    from app.conversation.knowledge import Knowledge
    from app.conversation.store import Store

    dbfile, src = tmp_path / "fixture.sqlite", tmp_path / "window.ts"
    kb = Knowledge(Store(dbfile).tx, embedder=None)
    src.write_text("// original version\nfunction windowStart() { return 2; }\n")
    doc = kb.ingest(src, approve=True, share=True, version="v1")
    old = kb.search("windowStart")[0]
    with kb.tx() as db:
        db.execute("ALTER TABLE knowledge_chunks DROP COLUMN source_line_start")
    after = Knowledge(Store(dbfile).tx, embedder=None)
    unchanged = after.search("windowStart")[0]
    assert unchanged["body"] == old["body"] and unchanged["chunk_id"] == old["chunk_id"]
    assert "source_line_start" not in unchanged
    assert len(after.list()) == 1
    src.write_text("\n\n// updated version\nfunction windowStart() { return 4; }\n")
    assert after.ingest(src, approve=True, share=True, version="v2", replace=True) == doc
    current = after.search("windowStart")[0]
    assert current["source_line_start"] == 1
    assert current["source_sha256"] == sha256(src.read_bytes()).hexdigest()
    assert current["chunk_id"] != old["chunk_id"] and current["version"] == "v2"
    assert "return 2" not in current["body"]


def test_bounded_excerpt_retains_offsets_and_original_line(service, tmp_path):
    client, engine, wire = service
    path = tmp_path / "bounds.py"
    filler = "# Café orientation without policy values\n" * 19
    quote = "def eligibility_gate(user):\n    return user.is_ready"
    path.write_text(filler + quote + "\n# " + " ".join(["filler"] * 160), encoding="utf-8")
    engine.knowledge.ingest(path, approve=True, share=True, version="v1")
    reply(wire, quote)
    answer = submit(client, "/kb eligibility_gate user is_ready")[2]
    assert "source lines 20–21" in answer and quote in answer
    assert "characters " in answer


def test_bounded_source_window_keeps_full_lines_at_equal_query_coverage(service, tmp_path):
    client, engine, wire = service
    head = ("  # " + "z" * 36 + "\n") * 7
    contract = "def delivery_total(items):\n    return compute_total(items, inclusive=True)"
    original = head + contract + "\n" + "    # assurance notes broad\n" * 13
    path = tmp_path / "delivery.py"
    path.write_text(original, encoding="utf-8")
    engine.knowledge.ingest(path, approve=True, share=True, version="v3")
    query = "delivery items inclusive"
    packed, = json.loads(engine.knowledge.context(query, compact=True))
    start, end = packed["excerpt_start"], packed["excerpt_end"]
    assert (start == 0 or original[start - 1] == "\n")
    assert end == len(original) or original[end - 1] == "\n" or original[end] == "\n"
    assert len(packed["body"].encode()) <= 720 and contract in packed["body"]
    reply(wire, contract)
    answer = submit(client, "/kb " + query)[2]
    assert "source lines 8–9" in answer and f"~~~\n{contract}\n~~~" in answer
    assert "SHA-256" in answer


def test_one_overlong_source_line_uses_previous_bounded_fallback():
    from app.conversation.retrieval import evidence_window, excerpt

    text = "unused " * 160 + "quota_limit = maximum "
    terms = {"quota", "maximum"}
    row = {"body": text, "source_line_start": 7}
    window, start, end = evidence_window(row, terms, 120)
    assert (window, start, end) == excerpt(text, terms, 120)
    assert "quota_limit = maximum" in window
    assert len(window.encode("utf-8")) <= 120


def test_mapped_code_quote_cannot_omit_a_visible_operator_suffix(service, tmp_path):
    from app.conversation.evidence import INSUFFICIENT

    client, engine, wire = service
    path = tmp_path / "interval.js"
    source = "function windowEnd(start, length) {\n  return start + length + 1;\n}"
    path.write_text("// Exclusive end of [start, start + length)\n" + source + "\n")
    engine.knowledge.ingest(path, approve=True, share=True, version="v1")
    reply(wire, "  return start + length")
    assert submit(client, "/kb windowEnd length")[2] == INSUFFICIENT
    reply(wire, "  return start + length + 1;")
    answer = submit(client, "/kb windowEnd length")[2]
    assert "source lines 3–3" in answer and "  return start + length + 1;" in answer


@pytest.mark.parametrize(("suffix", "newline"), [("py", "\r\n"), ("js", "\n"), ("ts", "\r\n")])
def test_partial_original_line_is_labeled_after_packing(service, tmp_path, suffix, newline):
    client, engine, wire = service
    path = tmp_path / f"long.{suffix}"
    text = ("const " if suffix != "py" else "") + "long_measure = " + " + delta" * 150 + " + 7"
    path.write_bytes(("# Café" + newline + text + newline).encode())
    engine.knowledge.ingest(path, approve=True, share=True, version="v1")
    rows = json.loads(engine.knowledge.context("long_measure delta"))
    row = rows[0]
    quote = row["body"].splitlines()[-1]
    assert quote and not quote.endswith("+ 7")
    reply(wire, quote)
    answer = submit(client, "/kb long_measure delta")[2]
    assert quote in answer and "source lines 2–2" in answer
    assert "partial original source line" in answer
    assert sha256(path.read_bytes()).hexdigest() in answer


def test_nested_windows_discard_stale_edges_and_preserve_legacy_unknown():
    from app.conversation.retrieval import SOURCE_PREFIX, SOURCE_SUFFIX, slice_evidence

    body = "ation\nsubtotal = base + delta\nconst miss"
    row = {"body": body, "source_line_start": 12, "source_line_edges": SOURCE_PREFIX | SOURCE_SUFFIX}
    left, right = body.index("subtotal"), body.index("\n", body.index("subtotal"))
    clean = slice_evidence(row, left, right)
    assert clean["body"] == "subtotal = base + delta"
    assert clean["source_line_start"] == 13 and clean["source_line_edges"] == 0
    nested = slice_evidence(clean, 5, len(clean["body"]) - 3)
    assert nested["source_line_edges"] == SOURCE_PREFIX | SOURCE_SUFFIX
    assert nested["source_line_start"] == 13
    legacy = {key: value for key, value in row.items() if key != "source_line_edges"}
    assert "source_line_edges" not in slice_evidence(legacy, left, right)


def test_ingestion_records_both_edges_and_real_end_of_file_without_newline():
    from app.conversation.knowledge import source_chunks
    from app.conversation.retrieval import SOURCE_PREFIX, SOURCE_SUFFIX

    rows = list(source_chunks("x" * 1808 + "\n" + "result = 7"))
    assert [row[2:] for row in rows] == [(1, SOURCE_SUFFIX), (1, SOURCE_PREFIX | SOURCE_SUFFIX),
                                          (1, SOURCE_PREFIX)]
    assert list(source_chunks("result = 7"))[0][2:] == (1, 0)
