from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import http.client
import json
from threading import Thread
from time import time

import pytest

from app.conversation.artifact_adapters import MAX_ARTIFACT_BODY, MAX_ARTIFACT_BYTES
from app.conversation.auth import auth_path, initialize
from app.conversation.security_workspaces import Workspaces
from app.conversation.server import make_server
from app.conversation.store import Problem, Store
from app.conversation.vulnerability_intelligence import CACHE_ENV, Cache
from app.conversation.vulnerability_records import Record


BURP = b"""<?xml version="1.0"?>
<!DOCTYPE issues [<!ELEMENT issues (issue*)>]>
<issues><issue><host>https://example.org/</host><name>Header observation</name>
<severity>Low</severity><confidence>Firm</confidence>
<issueDetail><![CDATA[<b>Cookie</b>: fixture-cookie-value
Observed header configuration at https://user:fixture-url-value@example.org/?session=discard-this.
password: fixture-password-value
]]></issueDetail><vulnerabilityClassifications><![CDATA[<a href="https://example.org">CWE-79</a>]]></vulnerabilityClassifications><requestresponse><request base64="true">fixture-raw-request</request></requestresponse>
</issue></issues>"""
NMAP = b"""<?xml version="1.0"?>
<!DOCTYPE nmaprun>
<?xml-stylesheet href="https://example.org/nmap.xsl" type="text/xsl"?>
<nmaprun><host><address addrtype="ipv4" addr="192.0.2.10"/>
<ports><port protocol="tcp" portid="443"><state state="open"/><service name="https"/>
<script id="fixture" output="fixture-script-output"/></port>
<port protocol="tcp" portid="80"><state state="closed"/></port></ports></host></nmaprun>"""
ZAP_XML = b"""<OWASPZAPReport><site name="https://example.org">
<alerts><alertitem><alert>Header observation</alert><riskdesc>Low</riskdesc>
<desc>&lt;p&gt;Observed header configuration&lt;/p&gt;</desc><pluginid>10001</pluginid><cweid>79</cweid>
<instances><instance><evidence>fixture-raw-response</evidence></instance></instances>
</alertitem></alerts></site></OWASPZAPReport>"""
ZAP_JSON = {"site": [{"@name": "https://example.org", "alerts": [
    {"alert": "Header observation", "riskdesc": "Low", "pluginid": "10001", "cweid": "79",
     "desc": "Observed header configuration"}]}]}
SARIF = {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "Fixture"}},
    "results": [{"ruleId": "fixture-rule", "level": "note", "message": {"text": "Observed header configuration"},
                 "locations": [{"physicalLocation": {"artifactLocation": {"uri": "file:///private/fixture-path"}}}]}]}]}
EVIDENCE = {"version": 1, "findings": [
    {"title": "Header observation", "description": "Header policy CVE-2024-12345",
     "evidence": "Observed header configuration.\nAuthorization: fixture-auth-value"}]}
HAR = {"log": {"version": "1.2", "entries": [
    {"request": {"url": "https://user:fixture-url-value@example.org/private?session=discard-this",
                 "method": "GET", "headers": [{"name": "Cookie", "value": "fixture-cookie-value"}]},
     "response": {"status": 200, "content": {"text": "fixture-raw-response"}}},
    {"request": {"url": "https://outside.example.org/", "method": "POST"},
     "response": {"status": 404}}]}}


def upload(target, kind="evidence", artifact=EVIDENCE):
    raw = artifact if isinstance(artifact, bytes) else json.dumps(artifact).encode()
    return {"target": target, "format": kind, "content": b64encode(raw).decode()}


@pytest.fixture
def workspace(tmp_path):
    workspaces = Workspaces(Store(tmp_path / "chat.sqlite"))
    project = workspaces.create({"kind": "pentest", "name": "Artifact fixtures"})["id"]
    return workspaces, project


@pytest.mark.parametrize("kind,artifact,host,observation,skipped", [
    ("burp", BURP, "example.org", "Reported confidence: Firm", 0),
    ("nmap", NMAP, "192.0.2.10", "Reported port: 443/tcp", 0),
    ("zap", ZAP_XML, "example.org", "Rule: 10001", 0),
    ("zap", ZAP_JSON, "example.org", "Rule: 10001", 0),
    ("har", HAR, "example.org", "Recorded response status: 200", 1),
    ("sarif", SARIF, "example.org", "Reported level: note", 0),
    ("evidence", EVIDENCE, "example.org", "Observed header configuration", 0),
])
def test_normalizes_and_redacts_all_formats(workspace, kind, artifact, host, observation, skipped):
    ws, project = workspace
    target = ws.add(project, "target", {"host": host})["id"]
    result = ws.import_artifact(project, upload(target, kind, artifact))
    assert result == {"id": result["id"], "duplicate": False, "findings_created": 1,
                      "evidence_created": 1, "skipped": skipped}
    finding, = ws.history(project, kind="finding")
    evidence, = ws.history(project, kind="evidence")
    manifest = ws.get(project, result["id"])
    assert finding["parent"] == manifest["parent"] == target
    assert evidence["parent"] == finding["id"]
    if kind in ("burp", "zap"):
        assert "CWE-79" in finding["data"]["description"]
    assert evidence["data"]["artifact_import"] == result["id"]
    assert manifest["data"]["records"] == [{"finding": finding["id"], "evidence": evidence["id"]}]
    text = evidence["data"]["text"]
    assert observation in text
    assert evidence["data"]["sha256"] == sha256(text.encode()).hexdigest()
    stored = json.dumps([finding, evidence, manifest])
    for discarded in ("fixture-cookie-value", "fixture-url-value", "discard-this", "fixture-auth-value",
                      "fixture-password-value", "fixture-raw-request", "fixture-raw-response",
                      "fixture-script-output", "fixture-path", "outside.example.org"):
        assert discarded not in stored


@pytest.mark.parametrize("kind,artifact,error", [
    ("burp", b'<!DOCTYPE issues [<!ENTITY x SYSTEM "file:///private/fixture">]><issues>&x;</issues>',
     "invalid_artifact_schema"),
    ("burp", b'<!DOCTYPE issues [<!ENTITY x "fixture">]><issues>&x;</issues>', "invalid_artifact_schema"),
    ("burp", b"<issues>" * 41 + b"</issues>" * 41, "artifact_complexity"),
    ("har", b'{"log":{"version":"1.2","entries":[],"entries":[]}}', "invalid_artifact_schema"),
    ("zap", {"site": [{}]}, "invalid_artifact_schema"),
    ("sarif", {"version": "2.0", "runs": []}, "invalid_artifact_schema"),
    ("evidence", {"version": True, "findings": []}, "invalid_artifact_schema"),
    ("evidence", {"version": 1, "findings": EVIDENCE["findings"] + [{}]}, "invalid_artifact_schema"),
    ("evidence", {"version": 1, "findings": EVIDENCE["findings"] * 251}, "artifact_complexity"),
    ("evidence", b"x" * (MAX_ARTIFACT_BYTES + 1), "artifact_size"),
    ("evidence", {"version": 1, "findings": []}, "no_matching_artifact_observations"),
    ("nmap", NMAP, "no_matching_artifact_observations"),
])
def test_rejects_invalid_or_unmatched_inputs_without_partial_writes(workspace, kind, artifact, error):
    ws, project = workspace
    target = ws.add(project, "target", {"host": "example.org"})["id"]
    with pytest.raises(Problem, match=error):
        ws.import_artifact(project, upload(target, kind, artifact))
    assert [row["kind"] for row in ws.history(project)] == ["target"]


def test_concurrent_retries_and_overlapping_imports(workspace):
    ws, project = workspace
    target = ws.add(project, "target", {"host": "example.org"})["id"]
    body = upload(target)
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(lambda _: ws.import_artifact(project, body), range(2))
    assert first["id"] == second["id"]
    assert first["duplicate"] != second["duplicate"]

    item = EVIDENCE["findings"][0]
    changed = item | {"evidence": "Another observation for the same finding."}
    result = ws.import_artifact(project, upload(target, artifact={"version": 1, "findings": [changed, item]}))
    assert (result["findings_created"], result["evidence_created"]) == (0, 1)
    assert len(ws.get(project, result["id"])["data"]["records"]) == 2
    equivalent = {"version": 1, "findings": [item | {"evidence": item["evidence"].replace(
        "fixture-auth-value", "different-value")}, changed, item]}
    assert ws.import_artifact(project, upload(target, artifact=equivalent))["id"] == result["id"]

    other = ws.create({"kind": "bug_bounty", "name": "Separate project"})["id"]
    with pytest.raises(Problem, match="not_found"):
        ws.import_artifact(other, body)
    other_target = ws.add(other, "target", {"host": "example.org"})["id"]
    assert ws.import_artifact(other, upload(other_target))["id"] != first["id"]
    with pytest.raises(Problem, match="not_found"):
        ws.get(other, first["id"])


def test_owner_api_retrieval_and_reporting(tmp_path, monkeypatch):
    class Provider:
        name = model = "fixture"
        demo = configured = True
        timeout = 2

    path = tmp_path / "chat.sqlite"
    password = "synthetic artifact fixture password"
    initialize(auth_path(path), password)
    server = make_server(path, Provider(), port=0)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    headers = {"Origin": f"http://127.0.0.1:{server.server_port}", "X-MY-Agent": "1",
               "Content-Type": "application/json"}

    def send(method, resource, body=None):
        with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)) as conn:
            conn.request(method, "/api/v1/" + resource, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read()), response.headers

    try:
        ws = Workspaces(server.engine.store)
        project = ws.create({"kind": "pentest", "name": "Owner import"})["id"]
        target = ws.add(project, "target", {"host": "example.org"})["id"]
        root = "workspaces/" + project
        endpoint = root + "/artifacts/import"
        assert send("POST", endpoint, upload(target))[0] == 401
        _, _, login = send("POST", "auth/login", {"password": password})
        headers["Cookie"] = login["Set-Cookie"].split(";", 1)[0]
        origin = headers.pop("Origin")
        assert send("POST", endpoint, upload(target))[0] == 403
        headers["Origin"] = origin
        status, result, _ = send("POST", endpoint, upload(target))
        assert status == 201
        assert send("POST", endpoint, upload(target))[0] == 200
        # The handler rejects Content-Length before reading any bytes. Writing
        # the body here can race the early close and hide the response.
        assert MAX_ARTIFACT_BODY == 656_384
        with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)) as conn:
            conn.request("POST", "/api/v1/" + endpoint,
                         headers=headers | {"Content-Length": str(MAX_ARTIFACT_BODY + 1)})
            response = conn.getresponse()
            assert response.status == 413
            assert json.loads(response.read())["error"] == "request_size"
        manifest, = send("GET", root + "/artifact_import?after=0")[1]
        assert manifest["id"] == result["id"]
        link, = manifest["data"]["records"]
        report_path = root + "/findings/" + link["finding"]
        assert send("GET", report_path + "/report")[0] == 403
        ws.add(project, "authorization", {"target": target, "written_permission": "Fixture permission",
               "rules_of_engagement": "Review provided text", "expires": "2099-01-01T00:00:00Z",
               "operations": ["evidence_review"], "approve": True})
        status, report, _ = send("GET", report_path + "/report")
        assert status == 200 and report["status"] == "unreviewed"
        assert report["integrity_failures"] == []
        assert report["triage"]["applicability"] == "indeterminate"
        assert report["triage"]["identifiers"] == ["CVE-2024-12345"]
        assert report["observations"][0]["id"] == link["evidence"]
        assert result["id"] in report["observations"][0]["source"]
        query = {"query": "header configuration", "include_evidence": True, "include_shared_knowledge": False}
        assert send("POST", root + "/context/resolve", query)[1]["evidence"][0]["id"] == link["evidence"]
        other = ws.create({"kind": "pentest", "name": "Other"})["id"]
        assert send("POST", "workspaces/" + other + "/context/resolve", query)[1]["evidence"] == []
        server.engine.knowledge.ingest_upload("header.txt", b"Header policy notes", approve=True, share=True)
        cache_path = tmp_path / "intel"
        cache = Cache(cache_path, create=True)
        advisory = Record(source="nvd", id="CVE-2024-12345", summary="Synthetic advisory background.")
        assert cache.store(advisory.source, advisory.id, [advisory], time())
        monkeypatch.setenv(CACHE_ENV, str(cache_path))
        refs = send("POST", report_path + "/references", {})[1]
        _, report, _ = send("GET", report_path + "/report")
        assert report["triage"]["advisories"][0]["id"] == advisory.id
        assert report["triage"]["applicability"] == "indeterminate"
        assert refs["knowledge"]
        assert refs["intelligence"][0]["excerpt"] == advisory.summary
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
