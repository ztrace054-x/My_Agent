"""Conservative, bounded comparison of supported advisory version expressions."""
from dataclasses import dataclass
from operator import eq, ge, gt, le, lt
import re

from app.security.redaction import redact_evidence

COMPARATORS = {"=": eq, "<": lt, "<=": le, ">": gt, ">=": ge}
PACKAGE = re.compile(r"(?:@[a-z0-9_.-]+/)?[a-z0-9][a-z0-9_.-]*", re.ASCII)
CPE_NAME = re.compile(r"[aho]:[a-z0-9_.-]+:[a-z0-9_.-]+", re.ASCII)
VERSION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.!+_~-]{0,59}", re.ASCII)
RELEASE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){0,7}", re.ASCII)
COMPARISON = re.compile(r"(<=|>=|==|<|>|=)?\s*([0-9]+(?:\.[0-9]+)*)", re.ASCII)
MAX_RULES = 32


@dataclass(frozen=True)
class VersionRule:
    ecosystem: str
    name: str
    checks: tuple[tuple[str, str], ...] | None
    fixed: str = ""


def component_name(ecosystem, name):
    if type(ecosystem) is not str or type(name) is not str or len(name) > 100 or not name.isascii():
        return None
    ecosystem = ecosystem.lower()
    if ecosystem == "cpe" and CPE_NAME.fullmatch(name):
        return ecosystem, name
    if ecosystem not in ("npm", "pypi") or not PACKAGE.fullmatch(name.lower()):
        return None
    if ecosystem == "pypi":
        if "/" in name:
            return None
        name = re.sub(r"[-_.]+", "-", name.lower())
    elif name != name.lower():
        return None
    return ecosystem, name


def release(ecosystem, value):
    if not isinstance(value, str) or not RELEASE.fullmatch(value):
        return None
    parts = value.split(".")
    if ecosystem == "npm":
        if len(parts) != 3 or any(part.startswith("0") and len(part) > 1 for part in parts):
            return None
        return tuple(map(int, parts))
    if ecosystem == "pypi":
        return tuple(map(int, parts)) + (0,) * (8 - len(parts))
    return None


def component(obj):
    if type(obj) is not dict or not {"ecosystem", "name", "version"} <= obj.keys() <= {
        "ecosystem", "name", "version", "exposure"
    }:
        return None
    identity = component_name(obj["ecosystem"], obj["name"])
    version = obj["version"]
    exposure = obj.get("exposure", "unknown")
    if (not identity or type(version) is not str or not VERSION.fullmatch(version)
            or exposure not in ("public", "internal", "unknown")
            or any(redact_evidence(value) != value for value in (*identity, version))):
        return None
    return dict(ecosystem=identity[0], name=identity[1], version=version, exposure=exposure)


def cpe_component(value):
    # Compare only exact, unqualified CPE versions. Platform and edition
    # qualifiers require configuration evaluation beyond a component match.
    parts = value.split(":")
    if value.startswith("cpe:/") and len(parts) == 5:
        part, vendor, product, version = parts[1].removeprefix("/"), *parts[2:]
    elif value.startswith("cpe:2.3:") and len(parts) == 13 and parts[6:] == ["*"] * 7:
        part, vendor, product, version = parts[2:6]
    else:
        return None
    return component(dict(ecosystem="cpe", name=f"{part}:{vendor}:{product}", version=version))


def github_checks(ecosystem, expression):
    if type(expression) is not str or len(expression) > 180:
        return None
    checks = []
    for part in expression.split(","):
        match = COMPARISON.fullmatch(part.strip())
        if not match or release(ecosystem, match[2]) is None:
            return None
        operator = match[1] or "="
        checks.append(("=" if operator == "==" else operator, match[2]))
    return tuple(checks) if len(checks) <= 8 else None


def osv_checks(ecosystem, row):
    range_type, events = row.get("type"), row.get("events")
    expected = {"npm": "SEMVER", "pypi": "ECOSYSTEM"}[ecosystem]
    if range_type != expected or type(events) is not list or not 1 <= len(events) <= 16:
        return None
    # Accept alternating introduced and fixed/last_affected events. Reject
    # incomplete, unsupported, or out-of-order expressions as a unit.
    rules = []
    previous = None
    for index, event in enumerate(events):
        if type(event) is not dict or len(event) != 1:
            return None
        key, version = next(iter(event.items()))
        current = release(ecosystem, version)
        if index % 2 == 0 and key == "introduced":
            if version == "0" and index == 0:
                lower = ()
            elif current is not None and (previous is None or current >= previous):
                lower = ((">=", version),)
            else:
                return None
        elif index % 2 == 1 and key in ("fixed", "last_affected") and current is not None:
            if lower:
                start = release(ecosystem, lower[0][1])
                if current < start or (current == start and key == "fixed"):
                    return None
            upper = ("<" if key == "fixed" else "<=", version)
            rules.append((lower + (upper,), version if key == "fixed" else ""))
            previous = current
        else:
            return None
    if len(events) % 2:
        rules.append((lower, ""))
    return rules


def matches(ecosystem, version, checks):
    if checks is None:
        return None
    if ecosystem == "cpe":
        # Unequal banner strings are insufficient to rule out backports,
        # variant formatting, or CPE matching rules.
        return True if len(checks) == 1 and tuple(checks[0]) == ("=", version) else None
    actual = release(ecosystem, version)
    if actual is None:
        return None
    for op, value in checks:
        boundary = release(ecosystem, value)
        if boundary is None or op not in COMPARATORS:
            return None
        if not COMPARATORS[op](actual, boundary):
            return False
    return True
