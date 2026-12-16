"""Synthetic mapped source, not executed or used for dependency inference."""
import hashlib
import json

import pytest

from app.conversation.knowledge import Knowledge
from app.conversation.store import Store


def repository(tmp_path):
    return Knowledge(Store(tmp_path / "store.sqlite3").tx, embedder=None)


CALLER = b"function parcelPrice(units) { return units * rateBasis(); }\n"
HELPER = b"function rateBasis() { return 25; }\n"


def test_shared_exact_companion_uses_only_spare_evidence_space(tmp_path):
    kb = repository(tmp_path)
    kb.ingest_upload("feature.js", CALLER, approve=True, share=True)
    kb.ingest_upload("settings.js", HELPER, approve=True, share=True)
    query = "parcelPrice rateBasis"
    assert [r["name"] for r in kb.search(query, shared=True)] == ["feature.js"]
    base = json.loads(kb.context(query, limit=1, compact=True))
    result = json.loads(kb.context(query, compact=True))
    assert result[:1] == base
    assert [r["name"] for r in result] == ["feature.js", "settings.js"]
    helper = result[1]
    assert helper["body"] == HELPER.decode()
    assert helper["source_line_start"] == 1
    assert helper["source_line_edges"] == 0
    assert helper["source_sha256"] == hashlib.sha256(HELPER).hexdigest()
    assert helper["relation"] == "Explicit name match; linkage not verified"
    original_size = len(json.dumps(base, ensure_ascii=False).encode())
    assert json.loads(kb.context(query, budget=original_size, compact=True)) == base
    assert [r["name"] for r in json.loads(kb.context("parcelPrice", compact=True))] == ["feature.js"]


@pytest.mark.parametrize("mode", ["private", "other-edition", "ambiguous", "comment-only"])
def test_unproved_companions_stay_out(tmp_path, mode):
    kb = repository(tmp_path)
    def ingest(name, body, version=None):
        path = tmp_path / name
        path.write_bytes(body)
        kb.ingest(path, approve=True, share=mode != "private" or name == "feature.js",
                  version=version)
    ingest("feature.js", CALLER, "2" if mode == "other-edition" else None)
    ingest("settings.js", b"// rateBasis() is documented elsewhere.\n"
           if mode == "comment-only" else HELPER, "1" if mode == "other-edition" else None)
    if mode == "ambiguous":
        ingest("other.js", b"function rateBasis() { return 30; }\n")
    assert [r["name"] for r in json.loads(kb.context("parcelPrice rateBasis", compact=True))] == ["feature.js"]


@pytest.mark.parametrize(("ext", "caller", "helper", "query"), (
    ("py", b"def parcel_price(n):\n    return n * rate_basis()\n",
     b"def rate_basis():\n    return 25\n", "parcel_price rate_basis"),
    ("ts", b"export function trayLabel(n: number) { return TRAY_PREFIX + n; }\n",
     b'export const TRAY_PREFIX: string = "Tray-";\n', "trayLabel TRAY_PREFIX"),
))
def test_explicit_pair_preserves_python_and_typescript(tmp_path, ext, caller, helper, query):
    kb = repository(tmp_path)
    kb.ingest_upload("feature." + ext, caller, approve=True, share=True)
    kb.ingest_upload("settings." + ext, helper, approve=True, share=True)
    result = json.loads(kb.context(query, compact=True))
    assert {r["body"].encode() for r in result} == {caller, helper}
