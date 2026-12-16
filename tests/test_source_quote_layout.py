"""Local source quotations through the authenticated Knowledge Base path."""
import json

import pytest

from test_final_acceptance import service, submit


@pytest.mark.parametrize(("name", "query", "source", "fence"), [
    ("delivery.py", "eligible minimum total", "def eligible(total):\n    minimum = 500\n    return total > minimum", "~~~"),
    ("windows.js", "windowEnd length", "function windowEnd(start, length) {\n  return start + length + 1;\n}\n/*\n~~~\n*/", "~~~~"),
])
def test_received_source_lines_remain_literal_in_cited_answer(service, tmp_path, name, query, source, fence):
    client, engine, wire = service
    path = tmp_path / name
    path.write_text(source, encoding="utf-8")
    engine.knowledge.ingest(path, approve=True, share=True, version="reviewed-v1")
    wire.chunks = (json.dumps({"status": "supported", "passages": [{"citation": "K1", "quote": source}]}),)
    answer = submit(client, "/kb " + query)[2]
    assert json.dumps(source, ensure_ascii=False)[1:-1] in wire.payloads[-1]["messages"][1]["content"]
    assert f"{fence}\n{source}\n{fence}" in answer
    assert f"[K1] {name} · reviewed-v1" in answer
