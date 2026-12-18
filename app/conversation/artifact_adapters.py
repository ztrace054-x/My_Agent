"""Bounded, offline normalization of selected fields from owner-supplied reports."""
import csv
from dataclasses import dataclass
from io import StringIO
from html import unescape
import json
import math
import re
from urllib.parse import urlsplit
from xml.etree.ElementTree import TreeBuilder
from xml.parsers import expat

from app.core.config import reject_constant, unique_object
from app.security.redaction import MASK, redact_evidence

from .advisory_versions import component, cpe_component
from .vulnerability_records import IDENTIFIERS, identifier

MAX_ARTIFACT_BYTES = 480 * 1024
MAX_ARTIFACT_BODY = 4 * ((MAX_ARTIFACT_BYTES + 2) // 3) + 1024
MAX_ROWS = 250
MAX_DEPTH = 40
MAX_NODES = 60_000
LABELS = {
    "burp": "Burp Suite XML", "nmap": "Nmap XML", "zap": "OWASP ZAP JSON or XML",
    "har": "Sanitized HAR", "sarif": "SARIF 2.1.0", "evidence": "Structured evidence JSON",
    "evidence-csv": "Structured evidence CSV",
}
URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,24}://[^\s<>\"']+")
SECRET_LINE = re.compile(
    r"(?im)\b(?:set-cookie|cookie|[\w-]*authorization|x-api-key)\s*[:=][^\n]*"
)
URL_PARAMETERS = re.compile(r"""[?&][^\s<>"'?&=]*=[^\s<>"'?&]*""")
MARKUP = re.compile(r"</?[a-zA-Z][^<>]*>")


class InvalidArtifact(ValueError):
    pass


class ArtifactLimit(InvalidArtifact):
    pass


@dataclass(frozen=True)
class Observation:
    host: str | None
    title: str
    description: str
    evidence: str
    component: dict[str, str] | None = None
    reported: dict[str, str] | None = None


def clean(value, limit):
    # Strip link contents and header values before persisting narrative text.
    value = URL.sub("[URL omitted]", unescape(value))
    value = URL_PARAMETERS.sub("[parameters omitted]", value)
    value = redact_evidence(SECRET_LINE.sub(MASK, MARKUP.sub(" ", value)))
    return " ".join(value.split())[:limit].strip()


def observation(host, title, description, evidence, *, details=None, reported=None):
    title, description, evidence = (
        clean(title, 200), clean(description, 8000), clean(evidence, 8000)
    )
    if not all((title, description, evidence)):
        raise InvalidArtifact
    return Observation(host, title, description, evidence, details, reported)


def mapping(value):
    if type(value) is not dict:
        raise InvalidArtifact
    return value


def sequence(value):
    if type(value) is not list:
        raise InvalidArtifact
    return value


def string(value):
    if type(value) is not str or not value.strip():
        raise InvalidArtifact
    return value


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise InvalidArtifact
    return value


def web_host(value):
    parts = urlsplit(string(value))
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidArtifact
    return parts.hostname


def json_document(text):
    obj = json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    stack = [(obj, 0)]
    count = 0
    while stack:
        value, depth = stack.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise ArtifactLimit
        if type(value) is dict:
            stack.extend((item, depth + 1) for item in value.values())
            for key in value:
                key.encode("utf-8")
        elif type(value) is list:
            stack.extend((item, depth + 1) for item in value)
        elif type(value) is str:
            value.encode("utf-8")
        elif type(value) is float and not math.isfinite(value):
            raise InvalidArtifact
    return mapping(obj)


def xml_document(text):
    # Expat recognizes the inert DOCTYPE declarations in common exports.
    # It must never interpret declared entities or load an external DTD.
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.specified_attributes = True
    builder = TreeBuilder()
    depth = count = 0

    def deny(*args):
        raise InvalidArtifact

    def start(tag, attrs):
        nonlocal count, depth
        count += 1
        depth += 1
        if depth > MAX_DEPTH or count > MAX_NODES:
            raise ArtifactLimit
        builder.start(tag, attrs)

    def end(tag):
        nonlocal depth
        depth -= 1
        builder.end(tag)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.EntityDeclHandler = deny
    parser.ExternalEntityRefHandler = deny
    parser.SkippedEntityHandler = deny
    parser.Parse(text, True)
    return builder.close()


def xml_text(node, tag, default=""):
    element = node.find(tag)
    return "".join(element.itertext()) if element is not None else default


def burp(root):
    if root.tag != "issues":
        raise InvalidArtifact
    for issue in root.findall("issue"):
        host = web_host(xml_text(issue, "host"))
        title = string(xml_text(issue, "name"))
        detail = xml_text(issue, "issueDetail") or xml_text(issue, "issueBackground")
        severity = xml_text(issue, "severity", "Unspecified")
        confidence = xml_text(issue, "confidence", "Unspecified")
        classifications = xml_text(issue, "vulnerabilityClassifications")
        weaknesses = dict.fromkeys(match[0].upper() for match in IDENTIFIERS["CWE"].finditer(classifications))
        references = " ".join(list(weaknesses)[:8])
        labels = reported_labels({"severity": severity, "confidence": confidence})
        yield observation(host, title, f"Burp Suite reported {title}. {references} {detail}",
                          f"Reported severity: {severity}\nReported confidence: {confidence}\n{detail}",
                          reported=labels)


def nmap(root):
    if root.tag != "nmaprun":
        raise InvalidArtifact
    for host in root.findall("host"):
        addresses = [string(node.get("addr")) for node in host.findall("address")
                     if node.get("addrtype") in ("ipv4", "ipv6")]
        if not addresses:
            raise InvalidArtifact
        for port in host.findall("ports/port"):
            protocol = port.get("protocol")
            port_id = string(port.get("portid"))
            state = port.find("state")
            if (protocol not in ("tcp", "udp", "sctp", "ip") or
                    not re.fullmatch(r"[0-9]{1,5}", port_id) or state is None):
                raise InvalidArtifact
            number = integer(int(port_id), 0, 65535)
            if string(state.get("state")) != "open":
                continue
            service = port.find("service")
            label = service.get("name", "") if service is not None else ""
            endpoint = f"{number}/{protocol}"
            cpes = service.findall("cpe") if service is not None else []
            details = cpe_component(cpes[0].text or "") if len(cpes) == 1 else None
            for address in addresses:
                yield observation(address, f"Reported open service on {endpoint}",
                                  f"Nmap recorded an open service on {endpoint}.",
                                  f"Reported port: {endpoint}\nReported service: {label or 'Unspecified'}",
                                  details=details)


def zap_issue(host, title, risk, description, rule, cwe):
    title = string(title)
    weakness = identifier(f"CWE-{cwe}") or ""
    return observation(host, title, f"OWASP ZAP reported {title}. {weakness} {description}",
                       f"Reported risk: {risk or 'Unspecified'}\nRule: {rule or 'Unspecified'}\n{description}")


def zap_xml(root):
    if root.tag != "OWASPZAPReport":
        raise InvalidArtifact
    for site in root.findall("site"):
        host = web_host(site.get("name"))
        for issue in site.findall("alerts/alertitem"):
            yield zap_issue(host, xml_text(issue, "alert"), xml_text(issue, "riskdesc"),
                            xml_text(issue, "desc"), xml_text(issue, "pluginid"), xml_text(issue, "cweid"))


def zap_json(obj):
    for site in sequence(obj.get("site")):
        site = mapping(site)
        host = web_host(site.get("@name"))
        for issue in sequence(site.get("alerts")):
            issue = mapping(issue)
            risk, description = issue.get("riskdesc", ""), issue.get("desc", "")
            rule, cwe = issue.get("pluginid", ""), issue.get("cweid", "")
            if (type(risk) is not str or type(description) is not str
                    or type(rule) not in (int, str) or type(cwe) not in (int, str)):
                raise InvalidArtifact
            yield zap_issue(host, issue.get("alert"), risk, description, str(rule), cwe)


def har_transactions(obj):
    log = mapping(obj.get("log"))
    if log.get("version") != "1.2":
        raise InvalidArtifact
    for entry in sequence(log.get("entries")):
        entry = mapping(entry)
        request = mapping(entry.get("request"))
        host = web_host(request.get("url"))
        method = request.get("method")
        if method not in ("GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH", "TRACE", "CONNECT"):
            raise InvalidArtifact
        status = integer(mapping(entry.get("response")).get("status"), 0, 599)
        if 0 < status < 100:
            raise InvalidArtifact
        yield host, method, status


def har(obj):
    for host, method, status in har_transactions(obj):
        yield observation(host, "Recorded HTTP traffic",
                          "An owner-supplied HAR recorded HTTP traffic for this target.",
                          f"Recorded method: {method}\nRecorded response status: {status or 'Unavailable'}")


def sarif(obj):
    if obj.get("version") != "2.1.0":
        raise InvalidArtifact
    for run in sequence(obj.get("runs")):
        run = mapping(run)
        string(mapping(mapping(run.get("tool")).get("driver")).get("name"))
        for result in sequence(run.get("results", [])):
            result = mapping(result)
            message = string(mapping(result.get("message")).get("text"))
            rule = string(result.get("ruleId", "Unspecified"))
            level = result.get("level", "warning")
            if level not in ("none", "note", "warning", "error"):
                raise InvalidArtifact
            yield observation(None, f"SARIF result: {rule}", f"SARIF reported {rule}. {message}",
                              f"Reported level: {level}\n{message}")


def structured(obj):
    if set(obj) != {"version", "findings"} or type(obj["version"]) is not int or obj["version"] != 1:
        raise InvalidArtifact
    for item in sequence(obj["findings"]):
        item = mapping(item)
        required = {"title", "description", "evidence"}
        if not required <= item.keys() <= required | {"component"}:
            raise InvalidArtifact
        details = component(item["component"]) if "component" in item else None
        if "component" in item and details is None:
            raise InvalidArtifact
        yield observation(None, string(item["title"]), string(item["description"]), string(item["evidence"]),
                          details=details)


CSV_FIELDS = {"title", "description", "evidence"}
CSV_CLASSIFICATION = {
    "severity": {"informational": "Informational", "low": "Low", "medium": "Medium",
                 "high": "High", "critical": "Critical", "unspecified": "Unspecified"},
    "confidence": {"tentative": "Tentative", "firm": "Firm", "certain": "Certain",
                   "low": "Low", "medium": "Medium", "high": "High", "unspecified": "Unspecified"},
}


def reported_labels(fields):
    return {field: values[level] for field, values in CSV_CLASSIFICATION.items()
            if (level := fields.get(field, "").strip().lower()) in values}


def csv_reader(text):
    if "\x00" in text:
        raise InvalidArtifact
    return csv.reader(StringIO(text, newline=""), strict=True)


def tabular_preview(raw):
    """Display redacted cells as literal text, not formulae or CSV exports."""
    try:
        reader = csv_reader(raw.decode("utf-8-sig"))
        header = next(reader, [])
        if (not 1 <= len(header) <= 32 or len(set(header)) != len(header)
                or any(not label.strip() for label in header)):
            raise InvalidArtifact
        excerpts = [{"kind": "table_header", "text": " | ".join(clean(label, 120) for label in header)}]
        count = 0
        truncated = any(len(label) > 120 for label in header)
        for cells in reader:
            if len(cells) != len(header):
                raise InvalidArtifact
            count += 1
            if count > MAX_ROWS:
                raise ArtifactLimit
            if count <= 8:
                snippets = [clean(value, 120) for value in cells]
                excerpts.append({"kind": "table_record", "text": " | ".join(snippets), "rows": [count]})
                truncated |= any(len(value) > 120 for value in cells)
        return {"status": "local_extraction", "document_class": "tabular_csv",
                "columns": len(header), "data_records": count, "extracted": excerpts,
                "truncated": truncated or count > 8}
    except csv.Error:
        raise InvalidArtifact from None


def structured_csv(text):
    reader = csv_reader(text)
    fields = next(reader, [])
    if (len(fields) != len(set(fields)) or not CSV_FIELDS <= set(fields) <= CSV_FIELDS | CSV_CLASSIFICATION.keys()):
        raise InvalidArtifact
    seen = False
    for cells in reader:
        if len(cells) != len(fields):
            raise InvalidArtifact
        row = dict(zip(fields, cells))
        if any(len(row[field]) > limit for field, limit in (("title", 200), ("description", 8000), ("evidence", 8000))):
            raise ArtifactLimit
        labels = reported_labels(row)
        if any(row.get(field, "").strip() and field not in labels for field in CSV_CLASSIFICATION):
            raise InvalidArtifact
        evidence = "\n".join([*(f"Reported {field}: {value}" for field, value in labels.items()),
                              string(row["evidence"])])
        seen = True
        yield observation(None, string(row["title"]), string(row["description"]), evidence, reported=labels)
    if not seen:
        raise InvalidArtifact


def parse_artifact(kind, raw):
    try:
        text = raw.decode("utf-8-sig")
        if kind == "evidence-csv":
            rows = structured_csv(text)
        elif kind in ("burp", "nmap") or (kind == "zap" and text.lstrip().startswith("<")):
            rows = {"burp": burp, "nmap": nmap, "zap": zap_xml}[kind](xml_document(text))
        else:
            rows = {"zap": zap_json, "har": har, "sarif": sarif, "evidence": structured}[kind](json_document(text))
        result = []
        for row in rows:
            if len(result) >= MAX_ROWS:
                raise ArtifactLimit
            result.append(row)
        return result
    except (ArtifactLimit, RecursionError):
        raise ArtifactLimit from None
    except (ValueError, csv.Error, expat.ExpatError):
        raise InvalidArtifact from None
