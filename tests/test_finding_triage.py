from base64 import b64encode
import json
from time import time

import pytest

from app.conversation.security_workspaces import Workspaces
from app.conversation.store import Problem, Store
from app.conversation.vulnerability_intelligence import CACHE_ENV, FRESH_SECONDS, Cache
from app.conversation.vulnerability_records import Record, cvss
from app.conversation.vulnerability_sources import normalize
from test_security_workspaces import grant as assessment_grant

CVE = "CVE-2099-12345"
GHSA = "GHSA-2345-cfgh-jmpq"
OSV = "PYSEC-2099-42"
HOST = "fixture.example"
IP = "192.0.2.10"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    ws = Workspaces(Store(tmp_path / "chat.sqlite"))
    project = ws.create({"kind": "pentest", "name": "Fixture"})["id"]
    target = ws.add(project, "target", {"host": HOST})["id"]
    cache_path = tmp_path / "intel"
    monkeypatch.setenv(CACHE_ENV, str(cache_path))
    cache = Cache(cache_path, create=True)
    return ws, project, target, cache


def grant(ws, project, target):
    ws.add(project, "authorization", {
        "target": target, "written_permission": "Owner fixture grant",
        "rules_of_engagement": "Offline evidence review only", "expires": "2099-01-01T00:00:00Z",
        "operations": ["evidence_review"], "approve": True,
    })


def imported(ws, project, target, kind, body):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    result = ws.import_artifact(project, dict(target=target, format=kind, content=b64encode(raw).decode()))
    manifest = ws.get(project, result["id"])
    entry, = manifest["data"]["records"]
    return entry | {"import": manifest["id"]}


def observed(version, *, ecosystem="npm", name="@fixture/library", exposure="public"):
    return dict(ecosystem=ecosystem, name=name, version=version, exposure=exposure)


def inventory(ws, project, target, details, advisory=None):
    finding = dict(title="Owner inventory observation", description=advisory or "Version reported by owner",
                   evidence="Synthetic software inventory", component=details)
    return imported(ws, project, target, "evidence", dict(version=1, findings=[finding]))


def store_github(cache, *, expression=">= 1.2.0, < 1.10.0", patched="1.10.0", ecosystem="npm",
                 name="@fixture/library", stamp=None, withdrawn=False):
    report = dict(ghsa_id=GHSA, cve_id=CVE, type="reviewed", withdrawn_at="fixture" if withdrawn else None,
                  vulnerabilities=[dict(package=dict(ecosystem=ecosystem, name=name),
                                        vulnerable_version_range=expression, first_patched_version=patched)])
    assert cache.store("github", CVE, normalize("github", CVE, [report]), stamp if stamp is not None else time())


def test_correlates_imports_and_prioritizes_potential_match_without_verifying(workspace):
    ws, project, target, cache = workspace
    store_github(cache)
    assert cache.store("kev", CVE, [Record("kev", CVE, kev=True, summary="Synthetic catalog entry.")], time())
    burp = imported(ws, project, target, "burp", f"""<issues><issue><host>https://{HOST}/</host>
        <name>Advisory observation</name><issueDetail>Possible {CVE}</issueDetail></issue></issues>""".encode())
    sarif = imported(ws, project, target, "sarif", {"version": "2.1.0", "runs": [
        {"tool": {"driver": {"name": "Fixture code analyzer"}},
         "results": [{"ruleId": GHSA, "message": {"text": "Advisory was raised from local source records"}}]}]})
    component = inventory(ws, project, target, observed("1.2.10"))

    other = ws.create({"kind": "bug_bounty", "name": "Other"})["id"]
    foreign_target = ws.add(other, "target", {"host": HOST})["id"]
    foreign = inventory(ws, other, foreign_target, observed("2.0.0"), CVE)
    sibling_target = ws.add(project, "target", {"host": "sibling.example"})["id"]
    sibling = inventory(ws, project, sibling_target, observed("2.0.0"), CVE)

    with pytest.raises(Problem, match="authorization_required"):
        ws.assessment(project, burp["finding"], triage=True)
    with pytest.raises(Problem, match="not_found"):
        ws.assessment(other, burp["finding"], triage=True)
    grant(ws, project, target)
    report = ws.assessment(project, burp["finding"], triage=True)
    assert report["status"] == "unreviewed"
    triage = report["triage"]
    assert triage["applicability"] == "potentially_affected"
    assert triage["priority"]["level"] == "expedited"
    links = {row["evidence"]: row for row in triage["correlations"]}
    assert links.keys() == {sarif["evidence"], component["evidence"]}
    assert links[sarif["evidence"]]["shared_identifiers"] == [GHSA]
    assert links[sarif["evidence"]]["different_format"]
    assert links[component["evidence"]]["component_match"]
    assert links[component["evidence"]]["artifact_import"] == component["import"]
    assert foreign["evidence"] not in json.dumps(triage) and sibling["evidence"] not in json.dumps(triage)
    remedy, = triage["recommendations"]
    assert remedy["fixed_version"] == "1.10.0" and remedy["evidence"] == [component["evidence"]]
    assert remedy["advisory"] == "github:" + GHSA
    assert all(row["retrieved"] and row["url"].startswith("https://") for row in triage["advisories"])

    decision = dict(snapshot=report["snapshot"], approve=False, outcome="false_positive", reason="Fixture review",
                    cvss_score=None, cvss_version=None)
    with pytest.raises(Problem, match="invalid_review"):
        ws.assessment(project, burp["finding"], decision)
    ws.assessment(project, burp["finding"], decision | {"approve": True})
    report = ws.assessment(project, burp["finding"], triage=True)
    assert report["status"] == "false_positive"
    assert report["triage"]["priority"]["level"] == "closed_by_owner"
    assert report["triage"]["false_positive"] == "owner_confirmed"
    assert report["triage"]["recommendations"] == []
    ws.assessment(project, burp["finding"], decision | {"approve": True, "outcome": "verified"})
    assert ws.assessment(project, burp["finding"], triage=True)["confidence"] == "owner_verified"


@pytest.mark.parametrize("exposure,priority", [("public", "expedited"), ("internal", "prioritize_review")])
def test_exposure_and_advisory_severity_prioritize_only_version_matches(workspace, exposure, priority):
    ws, project, target, cache = workspace
    store_github(cache)
    advisory = Record("nvd", CVE, scores=(cvss("", 8.0, "3.1"),))
    assert cache.store("nvd", CVE, [advisory], time())
    grant(ws, project, target)
    entry = inventory(ws, project, target, observed("1.5.0", exposure=exposure), CVE)
    triage = ws.assessment(project, entry["finding"], triage=True)["triage"]
    assert triage["applicability"] == "potentially_affected"
    assert triage["priority"]["level"] == priority


@pytest.mark.parametrize("version,expression,overrides,expected", [
    ("1.2.0", ">= 1.2.0, < 1.10.0", {}, "potentially_affected"),
    ("1.10.0", ">= 1.2.0, < 1.10.0", {}, "outside_reported_ranges"),
    ("1.2.0-beta.1", ">= 1.2.0, < 1.10.0", {}, "indeterminate"),
    ("1.2.3", "^1.2.0", {}, "indeterminate"),
    ("1.2.3", "< 1.10.0", {"withdrawn": True}, "indeterminate"),
    ("1.2.3", "< 1.10.0", {"stale": True}, "indeterminate"),
    ("1.2.3", "< 1.10.0", {"name": "@unrelated/library"}, "indeterminate"),
    ("1.2.3", "< 1.10.0", {"legacy": True}, "indeterminate"),
])
def test_version_boundaries_and_uncertainty(workspace, version, expression, overrides, expected):
    ws, project, target, cache = workspace
    overrides = overrides.copy()
    if overrides.pop("legacy", False):
        assert cache.store("github", CVE, [Record("github", GHSA, aliases=(CVE,),
                           affected=("@fixture/library: < 1.10.0",))], time())
    else:
        store_github(cache, expression=expression,
                     stamp=time() - 2 * FRESH_SECONDS if overrides.pop("stale", False) else None, **overrides)
    entry = inventory(ws, project, target, observed(version), CVE)
    grant(ws, project, target)
    report = ws.assessment(project, entry["finding"], triage=True)
    assert report["status"] == "unreviewed"
    triage = report["triage"]
    assert triage["applicability"] == expected
    if expected != "potentially_affected":
        assert triage["recommendations"] == []
        assert triage["review_signals"]
    if expected == "outside_reported_ranges":
        assert triage["priority"]["level"] == "routine_review"
        assert triage["false_positive"] == "possible_false_positive"


def test_multiple_versions_and_digest_failures(workspace):
    ws, project, target, cache = workspace
    store_github(cache)
    first = inventory(ws, project, target, observed("1.2.0"), CVE)
    second = inventory(ws, project, target, observed("1.10.0"), CVE)
    assert first["finding"] == second["finding"] and first["evidence"] != second["evidence"]
    grant(ws, project, target)
    report = ws.assessment(project, first["finding"], triage=True)
    assert report["triage"]["applicability"] == "conflicting_evidence"
    assert report["triage"]["false_positive"] == "needs_reconciliation"
    assert report["triage"]["recommendations"] == []
    assert not any(row["duplicate_of"] for row in report["observations"])

    with ws.store.tx() as db:
        db.execute("UPDATE security_records SET data=json_set(data,'$.component.version','1.2.0') WHERE id=?",
                   (second["evidence"],))
    modified = ws.assessment(project, first["finding"], triage=True)
    assert modified["snapshot"] != report["snapshot"]
    assert modified["integrity_failures"] == [second["evidence"]]
    assert modified["triage"]["recommendations"] == []
    assert not modified["triage"]["complete"]


@pytest.mark.parametrize("listed_versions", [[], [f"3.{i}" for i in range(48)]])
def test_osv_pypi_ranges_and_source_disagreement(workspace, listed_versions):
    ws, project, target, cache = workspace
    payload = dict(id=OSV, aliases=[CVE], affected=[dict(package=dict(ecosystem="PyPI", name="Fixture.Lib"),
        versions=listed_versions, ranges=[dict(type="ECOSYSTEM", events=[{"introduced": "1.2"}, {"fixed": "1.4"},
                                              {"introduced": "2.0"}, {"last_affected": "2.2"}])])])
    assert cache.store("osv", CVE, normalize("osv", CVE, payload), time())
    entry = inventory(ws, project, target, observed("1.2.0", ecosystem="PyPI", name="fixture_lib"), CVE)
    grant(ws, project, target)
    report = ws.assessment(project, entry["finding"], triage=True)
    assert report["triage"]["applicability"] == "potentially_affected"
    if listed_versions:
        assert report["triage"]["recommendations"] == []
    else:
        assert report["triage"]["recommendations"][0]["fixed_version"] == "1.4"

    store_github(cache, ecosystem="pip", name="fixture-lib", expression=">= 1.3, < 1.5", patched="1.5")
    # GitHub's PyPI ecosystem appears as "pip"; a matching newer lower bound
    # disputes the same CVE without changing the owner review outcome.
    report = ws.assessment(project, entry["finding"], triage=True)
    assert report["triage"]["applicability"] == "conflicting_evidence"
    assert not report["triage"]["recommendations"] and report["status"] == "unreviewed"


def test_nmap_exact_cpe_and_conditional_nvd_configurations(workspace):
    ws, project, _, cache = workspace
    target = ws.add(project, "target", {"host": IP})["id"]
    grant(ws, project, target)
    imported(ws, project, target, "nmap", f"""<nmaprun><host><address addrtype="ipv4" addr="{IP}"/>
        <ports><port protocol="tcp" portid="443"><state state="open"/>
        <service name="https"><cpe>cpe:/a:fixture:server:1.2.3</cpe></service>
        </port></ports></host></nmaprun>""".encode())
    entry = imported(ws, project, target, "evidence", {"version": 1, "findings": [
        {"title": "Recorded advisory", "description": CVE, "evidence": "Owner-supplied observation"}]})
    node = dict(operator="OR", cpeMatch=[dict(vulnerable=True, criteria="cpe:2.3:a:fixture:server:1.2.3:*:*:*:*:*:*:*")])
    config = dict(nodes=[node])
    payload = {"vulnerabilities": [{"cve": {"id": CVE, "configurations": [config]}}]}
    assert cache.store("nvd", CVE, normalize("nvd", CVE, payload), time())
    triage = ws.assessment(project, entry["finding"], triage=True)["triage"]
    assert triage["applicability"] == "potentially_affected"
    assert triage["observations"][0]["format"] == "nmap"
    assert triage["recommendations"] == []

    node["operator"] = "AND"
    assert cache.store("nvd", CVE, normalize("nvd", CVE, payload), time())
    triage = ws.assessment(project, entry["finding"], triage=True)["triage"]
    assert triage["applicability"] == "indeterminate"


@pytest.mark.parametrize("secondary", ["missing", "stale", "uncomparable", "current", "alias"])
def test_outside_ranges_requires_a_comparison_for_each_cited_advisory(workspace, secondary):
    ws, project, target, cache = workspace
    other_cve = "CVE-2099-12346"
    store_github(cache)
    identifiers = f"{CVE}, {GHSA if secondary == 'alias' else other_cve}"
    if secondary in {"stale", "uncomparable", "current"}:
        report = {
            "ghsa_id": "GHSA-2345-cfgh-jmpj", "cve_id": other_cve, "type": "reviewed",
            "vulnerabilities": [{
                "package": {"ecosystem": "npm",
                            "name": "@fixture/other" if secondary == "uncomparable" else "@fixture/library"},
                "vulnerable_version_range": "< 1.10.0",
                "first_patched_version": "1.10.0",
            }],
        }
        stamp = time() - 30 * 3600 if secondary == "stale" else time()
        assert cache.store("github", other_cve, normalize("github", other_cve, [report]), stamp)
    entry = inventory(ws, project, target, observed("1.10.0"), identifiers)
    ws.add(project, "authorization", assessment_grant(target, operations=["assessment_plan", "evidence_review"]))

    assessment = ws.assessment(project, entry["finding"], triage=True)
    triage = assessment["triage"]
    comparable = secondary in {"current", "alias"}
    assert assessment["status"] == "unreviewed"
    assert triage["applicability"] == ("outside_reported_ranges" if comparable else "indeterminate")
    assert triage["false_positive"] == ("possible_false_positive" if comparable else "insufficient_evidence")
    assert triage["evaluations"] and all(row["status"] == "outside_reported_ranges"
                                         for row in triage["evaluations"])
    assert not triage["recommendations"]
    if not comparable:
        assert any("lacks a current comparable range" in signal for signal in triage["review_signals"])
    draft = ws.report_export(project, target, {}, None)
    exported, = draft["report"]["findings"]
    assert draft["approval"] is None and exported["applicability"] == triage["applicability"]
    assert exported["disposition"] == "unreviewed" and not exported["remediation_candidates"]
