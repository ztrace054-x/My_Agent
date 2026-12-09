"""Read reviewed, ship-with-release notes; never fetch upstream content."""
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import urlsplit

from app.core.config import read_json

ROOT = Path(__file__).resolve().parents[2] / "config" / "knowledge-packs"
MAX_PACK_BYTES = 4096
FIELDS = {"id", "publisher", "source_version", "url", "revision",
          "reviewed_on", "review_by", "rights", "sha256"}
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
PUBLISHER_HOSTS = {
    "OWASP": {"asvs.owasp.org", "api-security.owasp.org"},
    "MITRE CWE": {"cwe.mitre.org"},
    "NIST": {"pages.nist.gov", "csrc.nist.gov"},
    "GitHub": {"docs.github.com"},
    "PostgreSQL": {"www.postgresql.org"},
}


def catalog(*, root=ROOT, today=None):
    today = today if today is not None else datetime.now(timezone.utc).date()
    path = (root / "catalog.json").resolve()
    if path.parent != root.resolve():
        raise ValueError("Invalid knowledge pack catalog path")
    entries = read_json(path)
    if type(entries) is not list or not 1 <= len(entries) <= 48:
        raise ValueError("Invalid knowledge pack catalog")
    result, digests = {}, set()
    for entry in entries:
        if (type(entry) is not dict or entry.keys() != FIELDS
                or any(type(value) is not str or not value or len(value) > 256
                       or not value.isascii() or not value.isprintable()
                       for value in entry.values())):
            raise ValueError("Invalid knowledge pack metadata")
        ident, digest = entry["id"], entry["sha256"]
        if (len(ident) > 56 or not ID.fullmatch(ident) or ident in result
                or not re.fullmatch(r"[0-9a-f]{64}", digest) or digest in digests
                or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", entry["revision"])):
            raise ValueError("Invalid or duplicate knowledge pack identity")
        url = urlsplit(entry["url"])
        if (url.scheme != "https" or url.netloc not in PUBLISHER_HOSTS.get(entry["publisher"], ())
                or not url.path.startswith("/") or url.query or url.fragment):
            raise ValueError("Invalid knowledge pack source")
        reviewed, due = (date.fromisoformat(entry[field]) for field in ("reviewed_on", "review_by"))
        if reviewed.isoformat() != entry["reviewed_on"] or due.isoformat() != entry["review_by"] or reviewed >= due:
            raise ValueError("Invalid knowledge pack review period")
        status = "scheduled" if today < reviewed else "overdue" if today >= due else "reviewed"
        result[ident] = dict(entry, freshness=status)
        digests.add(digest)
    return result


def load(ident, *, root=ROOT, today=None):
    entry = catalog(root=root, today=today).get(ident)
    if not entry:
        raise ValueError("Unknown knowledge pack")
    if entry["freshness"] != "reviewed":
        raise ValueError("Knowledge pack is outside its review period")
    path = (root / (ident + ".md")).resolve()
    if path.parent != root.resolve() or not path.is_file():
        raise ValueError("Invalid knowledge pack resource")
    with path.open("rb") as stream:
        raw = stream.read(MAX_PACK_BYTES + 1)
    if len(raw) > MAX_PACK_BYTES or sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError("Knowledge pack does not match its reviewed checksum")
    return entry, raw


def indexed_version(entry):
    return (f"{entry['publisher']} {entry['source_version']}; notes {entry['revision']}; "
            f"reviewed {entry['reviewed_on']}; review by {entry['review_by']}")
