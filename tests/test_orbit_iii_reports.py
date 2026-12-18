"""Owner-supplied synthetic evidence only. No target operations."""
from hashlib import sha256
import json

import pytest

from app.conversation.artifact_adapters import InvalidArtifact, parse_artifact
from app.conversation.security_workspaces import Workspaces
from test_artifact_imports import BURP, upload, workspace  # noqa: F401
from test_artifact_review import login, post, service, upload as preview  # noqa: F401

CSV = ("title,description,evidence,severity,confidence\r\n"
       'Policy observation,"Owner-supplied Bengali note: নথি","Observed configuration.\nCookie: fixture-only-cookie",low,firm\r\n'
       'Policy observation,"Owner-supplied Bengali note: নথি","Observed configuration.\nCookie: fixture-only-cookie",low,firm\r\n').encode()


def test_locally_preview_and_import_csv_preserve_redacted_provenance(service):
    server, provider, req = service()
    ws = Workspaces(server.engine.store)
    project = ws.create({"kind": "pentest", "name": "Supplied report fixture"})["id"]
    target = ws.add(project, "target", {"host": "example.org"})["id"]
    cookie = login(req)
    status, result = post(req, project, preview(CSV, name="fixture.csv", kind="evidence-csv"), cookie)
    assert status == 200 and result["distinct"] == 1 and result["observations"] == 2
    assert result["source_sha256"] == sha256(CSV).hexdigest()
    assert result["extracted"][0]["rows"] == [1, 2]
    assert "Reported severity: Low" in result["extracted"][0]["text"]
    assert "Reported confidence: Firm" in result["extracted"][0]["text"]
    assert "fixture-only-cookie" not in json.dumps(result)
    assert [row["kind"] for row in ws.history(project)] == ["target"]
    status, _, raw = req("POST", f"workspaces/{project}/artifacts/import", upload(target, "evidence-csv", CSV), cookie)
    assert status == 201
    record = ws.get(project, json.loads(raw)["id"])
    assert record["data"]["source_versions"] == [sha256(CSV).hexdigest()]
    assert provider.calls == 0
    assert not server.engine.knowledge.list()


def test_normalized_duplicate_keeps_distinct_source_versions(workspace):
    ws, project = workspace
    target = ws.add(project, "target", {"host": "example.org"})["id"]
    other = BURP.replace(b"fixture-cookie-value", b"fixture-alternate-cookie")
    a = ws.import_artifact(project, upload(target, "burp", BURP))
    b = ws.import_artifact(project, upload(target, "burp", other))
    c = ws.import_artifact(project, upload(target, "burp", BURP))
    assert a["id"] == b["id"] == c["id"] and b["duplicate"] and c["duplicate"]
    stored = ws.get(project, a["id"])["data"]
    assert stored["source_versions"] == [sha256(raw).hexdigest() for raw in (BURP, other)]
    evidence, = ws.history(project, kind="evidence")
    assert evidence["data"]["source_sha256"] == sha256(BURP).hexdigest()
    assert "fixture-alternate-cookie" not in json.dumps(stored)


@pytest.mark.parametrize("bad", [
    b"title,description,evidence,title\na,b,c,d\n",
    b"title,description,evidence\na,b\n",
    b"title,description,evidence\na,b,c,d\n",
    b"title,description,evidence\na,b,\"unfinished",
    b"title,description,evidence,severity,confidence\na,b,c,critical,pretend-verified\n",
])
def test_bad_csv_is_rejected_as_schema_error(bad):
    with pytest.raises(InvalidArtifact):
        parse_artifact("evidence-csv", bad)


@pytest.mark.parametrize("raw", [b'{"status":"draft","status":"done"}', b'{"score":NaN}', b'[1e400]'])
def test_ambiguous_json_never_presents_a_normal_local_preview(service, raw):
    server, provider, req = service()
    project = Workspaces(server.engine.store).create({"kind": "pentest", "name": "Synthetic fixture"})["id"]
    status, _ = post(req, project, preview(raw, name="fixture.json", kind="document"), login(req))
    assert status == 400 and provider.calls == 0


def test_csv_summary_displays_literals_and_keeps_table_local(service):
    server, provider, req = service()
    ws = Workspaces(server.engine.store)
    project = ws.create({"kind": "pentest", "name": "Local fixture"})["id"]
    raw = 'বিভাগ,score,comment\r\n"First, team",12,=1+2\r\nSecond,5,Cookie: fixture-cookie-cell\r\n'.encode()
    status, result = post(req, project, preview(raw, name="table.csv", kind="document"), login(req))
    assert status == 200 and result["document_class"] == "tabular_csv"
    assert (result["columns"], result["data_records"]) == (3, 2)
    assert result["extracted"][1]["text"] == "First, team | 12 | =1+2"
    assert "fixture-cookie-cell" not in json.dumps(result)
    assert result["source_sha256"] == sha256(raw).hexdigest()
    assert not ws.history(project) and not server.engine.knowledge.list() and provider.calls == 0


def test_source_hash_record_and_reported_severity_survive_export(service):
    from test_security_workspaces import grant
    server, provider, _ = service()
    ws = Workspaces(server.engine.store)
    project = ws.create({"kind": "pentest", "name": "Supplied report fixture"})["id"]
    target = ws.add(project, "target", {"host": "example.org"})["id"]
    ws.add(project, "authorization", grant(target, operations=["assessment_plan", "evidence_review"]))
    imported = ws.import_artifact(project, upload(target, "evidence-csv", CSV))
    manifest = ws.get(project, imported["id"])
    link, = manifest["data"]["records"]
    report = ws.report_export(project, target, {}, server.engine.knowledge)
    finding, = report["report"]["findings"]
    item, = finding["observations"]
    assert finding["disposition"] == "unreviewed"
    assert finding["remediation_status"] == "evidence_review_pending" and finding["owner_cvss"] is None
    assert item["id"] == link["evidence"] and (item["source_sha256"], item["source_record"]) == (sha256(CSV).hexdigest(), 1)
    assert item["reported"] == {"severity": "Low", "confidence": "Firm"}
    assert "Source-reported severity: Low (not independent verification)." in report["markdown"]
    assert "fixture-only-cookie" not in json.dumps(report) and provider.calls == 0


def test_version_capacity_keeps_first_and_last_and_duplicates_idempotent(workspace):
    from app.conversation.artifact_imports import MAX_SOURCE_VERSIONS
    from app.conversation.store import Problem
    ws, project = workspace
    target = ws.add(project, "target", {"host": "example.org"})["id"]
    sources = [BURP.replace(b"fixture-cookie-value", f"synthetic-cookie-{i}".encode())
               for i in range(MAX_SOURCE_VERSIONS + 1)]
    results = [ws.import_artifact(project, upload(target, "burp", raw)) for raw in sources[:-1]]
    assert len({x["id"] for x in results}) == 1 and all(x["duplicate"] for x in results[1:])
    first = results[0]["id"]
    with pytest.raises(Problem, match="artifact_version_limit"):
        ws.import_artifact(project, upload(target, "burp", sources[-1]))
    expected = [sha256(raw).hexdigest() for raw in sources[:-1]]
    assert ws.get(project, first)["data"]["source_versions"] == expected
    assert ws.import_artifact(project, upload(target, "burp", sources[0]))["duplicate"]
    assert ws.get(project, first)["data"]["source_versions"] == expected


def test_report_provenance_respects_original_adapter_order_after_filtering(workspace):
    from test_artifact_imports import HAR
    ws, project = workspace
    target = ws.add(project, "target", {"host": "outside.example.org"})["id"]
    result = ws.import_artifact(project, upload(target, "har", HAR))
    assert result["skipped"] == 1
    evidence, = ws.history(project, kind="evidence")
    assert evidence["data"]["source_record"] == 2
    assert evidence["data"]["source_sha256"] == sha256(json.dumps(HAR).encode()).hexdigest()


@pytest.mark.parametrize(("raw", "expected"), [
    (b"one,two\n1,2\n", (2, 1)), (b"one,two\r\n", (2, 0)),
    (b'one,two\n"line 1\nline 2",x\n', (2, 1)),
    ("শিরোনাম,উপাত্ত\nকথা,৪১\n".encode(), (2, 1)),
    (b"\xef\xbb\xbfone\nvalue\n", (1, 1)),
    (b"one,two\n1\n", None), (b"one,one\n1,2\n", None),
    (b'one,two\n"unfinished,2\n', None), (b"one,two\n0,1\x00\n", None),
    (b"one\n" + b"value\n"*251, None), (b"\xffbad", None),
])
def test_table_preview_shape_and_bounds(raw, expected):
    from app.conversation.artifact_adapters import tabular_preview
    if expected is None:
        with pytest.raises(ValueError):
            tabular_preview(raw)
    else:
        result = tabular_preview(raw)
        assert (result["columns"], result["data_records"]) == expected
