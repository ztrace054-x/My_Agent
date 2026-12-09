"""Atomically attach redacted report observations to existing workspace records."""
import base64
from hashlib import sha256
import json

from .artifact_adapters import (
    ArtifactLimit, InvalidArtifact, LABELS, MAX_ARTIFACT_BYTES, parse_artifact,
)
from .store import Problem, now, uid


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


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
    return obj["target"], obj["format"], rows


def attach(db, project, target, kind, rows):
    def insert(ident, record_kind, parent, data):
        db.execute("""INSERT INTO security_records(project,id,kind,parent,data,created)
                      VALUES(?,?,?,?,?,?)""", (project, ident, record_kind, parent, json.dumps(data), now()))

    # Compare only normalized, redacted observations. The digest never covers raw bytes.
    normalized = sorted({(row.title, row.description, row.evidence) for row in rows})
    fingerprint = digest(json.dumps([1, kind, normalized]))
    existing = db.execute("""SELECT id FROM security_records
                             WHERE project=? AND parent=? AND kind='artifact_import'
                             AND json_extract(data,'$.sha256')=? LIMIT 1""",
                          (project, target, fingerprint)).fetchone()
    if existing:
        return dict(id=existing["id"], duplicate=True, findings_created=0, evidence_created=0)

    import_id = uid()
    provenance = {"artifact_import": import_id, "artifact_format": kind}
    links = []
    findings_created = evidence_created = 0
    for title, description, text in normalized:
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
        evidence = db.execute("""SELECT id FROM security_records
                                 WHERE project=? AND parent=? AND kind='evidence'
                                 AND json_extract(data,'$.sha256')=? AND json_extract(data,'$.text')=?
                                 ORDER BY seq LIMIT 1""", (project, finding_id, evidence_hash, text)).fetchone()
        if evidence:
            evidence_id = evidence["id"]
        else:
            evidence_id = uid()
            insert(evidence_id, "evidence", finding_id,
                   dict(finding=finding_id, name=LABELS[kind], source=f"{LABELS[kind]} import {import_id}",
                        text=text, sha256=evidence_hash, **provenance))
            evidence_created += 1
        links.append({"finding": finding_id, "evidence": evidence_id})

    insert(import_id, "artifact_import", target,
           dict(name=LABELS[kind], format=kind, sha256=fingerprint, records=links))
    return dict(id=import_id, duplicate=False, findings_created=findings_created,
                evidence_created=evidence_created)
