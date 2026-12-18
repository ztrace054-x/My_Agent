"""Atomically attach redacted report observations to existing workspace records."""
import base64
from hashlib import sha256
import json
import re

from .advisory_versions import component
from .artifact_adapters import (
    ArtifactLimit, CSV_CLASSIFICATION, InvalidArtifact, LABELS, MAX_ARTIFACT_BYTES, MAX_ROWS, parse_artifact,
)
from .store import Problem, now, uid


SOURCE_HASH = re.compile(r"[0-9a-f]{64}")
MAX_SOURCE_VERSIONS = 16


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def component_digest(text, details):
    return digest(json.dumps([text, details], sort_keys=True))


def valid_evidence(data):
    if (type(data) is not dict or type(data.get("text")) is not str
            or type(data.get("sha256")) is not str or type(data.get("name")) is not str
            or ("source" in data and type(data["source"]) is not str)):
        return False
    try:
        if digest(data["text"]) != data["sha256"]:
            return False
    except UnicodeError:
        return False
    if {"source_sha256", "source_record"} & data.keys():
        if (not isinstance(data.get("source_sha256"), str) or not SOURCE_HASH.fullmatch(data["source_sha256"])
                or type(data.get("source_record")) is not int or not 1 <= data["source_record"] <= MAX_ROWS):
            return False
    if "reported" in data:
        labels = data["reported"]
        if (not isinstance(labels, dict) or not labels or any(
                field not in CSV_CLASSIFICATION or value not in CSV_CLASSIFICATION[field].values()
                for field, value in labels.items())):
            return False
    if "component" not in data and "component_sha256" not in data:
        return True
    details = data.get("component")
    return (details is not None and component(details) == details
            and component_digest(data["text"], details) == data.get("component_sha256"))


def request_data(obj):
    if (type(obj) is not dict or set(obj) != {"target", "format", "content"} or type(obj["format"]) is not str
            or obj["format"] not in LABELS or type(obj["target"]) is not str
            or len(obj["target"]) != 36 or type(obj["content"]) is not str):
        raise Problem(400, "invalid_artifact_request")
    content = obj["content"]
    if len(content) > 4 * ((MAX_ARTIFACT_BYTES + 2) // 3):
        raise Problem(413, "artifact_size")
    try:
        raw = base64.b64decode(content, validate=True)
    except ValueError:
        raise Problem(400, "invalid_artifact_request") from None
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise Problem(413, "artifact_size")
    try:
        rows = parse_artifact(obj["format"], raw)
    except ArtifactLimit:
        raise Problem(413, "artifact_complexity") from None
    except InvalidArtifact:
        raise Problem(400, "invalid_artifact_schema") from None
    return obj["target"], obj["format"], rows, sha256(raw).hexdigest()


def attach(db, project, target, kind, rows, source_sha256):
    def insert(ident, record_kind, parent, data):
        db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                      VALUES(?,?,?,?,?,?)""", (project, ident, record_kind, parent, json.dumps(data), now()))

    # Preserve the stable normalized fingerprint separately from the input hash.
    originals = {}
    for ordinal, row in rows:
        key = (row.title, row.description, row.evidence, json.dumps(row.component, sort_keys=True))
        originals.setdefault(key, (ordinal, row.reported))
    normalized = sorted(originals)
    if all(details == "null" for _, _, _, details in normalized):
        fingerprint = digest(json.dumps([1, kind, [row[:3] for row in normalized]]))
    else:
        fingerprint = digest(json.dumps([2, kind, normalized]))
    existing = db.execute("""SELECT id, data FROM security_records
                             WHERE project=? AND parent=? AND kind='artifact_import'
                             AND json_extract(data,'$.sha256')=? LIMIT 1""",
                          (project, target, fingerprint)).fetchone()
    if existing:
        manifest = json.loads(existing["data"])
        versions = manifest.get("source_versions", [])
        if (not isinstance(versions, list) or len(versions) > MAX_SOURCE_VERSIONS
                or any(not isinstance(value, str) or not SOURCE_HASH.fullmatch(value) for value in versions)):
            raise Problem(409, "invalid_artifact_provenance")
        if source_sha256 not in versions:
            if len(versions) >= MAX_SOURCE_VERSIONS:
                raise Problem(413, "artifact_version_limit")
            manifest["source_versions"] = [*versions, source_sha256]
            db.execute("UPDATE security_records SET data=? WHERE project=? AND id=? AND kind='artifact_import'",
                       (json.dumps(manifest), project, existing["id"]))
        return dict(id=existing["id"], duplicate=True, findings_created=0, evidence_created=0)

    import_id = uid()
    provenance = {"artifact_import": import_id, "artifact_format": kind}
    links = []
    findings_created = evidence_created = 0
    for title, description, text, raw_component in normalized:
        finding = db.execute("""SELECT id FROM security_records
                                WHERE project=? AND parent=? AND kind='finding'
                                AND json_extract(data,'$.title')=? AND json_extract(data,'$.description')=?
                                ORDER BY seq LIMIT 1""", (project, target, title, description)).fetchone()
        if finding:
            finding_id = finding["id"]
        else:
            finding_id = uid()
            insert(finding_id, "finding", target,
                   dict(title=title, description=description, target=target, **provenance))
            findings_created += 1

        evidence_hash = digest(text)
        details = json.loads(raw_component)
        details_hash = component_digest(text, details) if details else ""
        evidence = db.execute("""SELECT id FROM security_records
                                 WHERE project=? AND parent=? AND kind='evidence'
                                 AND json_extract(data,'$.sha256')=? AND json_extract(data,'$.text')=?
                                 AND COALESCE(json_extract(data,'$.component_sha256'),'')=?
                                 ORDER BY seq LIMIT 1""", (project, finding_id, evidence_hash, text, details_hash)).fetchone()
        if evidence:
            evidence_id = evidence["id"]
        else:
            evidence_id = uid()
            ordinal, reported = originals[title, description, text, raw_component]
            data = dict(finding=finding_id, name=LABELS[kind], source=f"{LABELS[kind]} import {import_id}",
                        text=text, sha256=evidence_hash, source_sha256=source_sha256,
                        source_record=ordinal, **provenance)
            if reported:
                data["reported"] = reported
            if details:
                data.update(component=details, component_sha256=details_hash)
            insert(evidence_id, "evidence", finding_id, data)
            evidence_created += 1
        links.append({"finding": finding_id, "evidence": evidence_id})

    insert(import_id, "artifact_import", target,
           dict(name=LABELS[kind], format=kind, sha256=fingerprint, records=links,
                source_versions=[source_sha256]))
    return dict(id=import_id, duplicate=False, findings_created=findings_created,
                evidence_created=evidence_created)
