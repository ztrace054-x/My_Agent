"""Owner-approved, single-record reads from the fixed public source catalog."""
from base64 import b64decode
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Context, Decimal, localcontext
from hashlib import sha1, sha256
import http.client
import json
import os
import re
from threading import Lock
from time import monotonic, time
import unicodedata
from urllib.parse import quote, urlencode
from uuid import uuid4

from app.core.config import reject_constant, unique_object
from .providers import PhaseDeadline, ProviderFailure
from .research_web import public_connection
from .store import Problem
from .vulnerability_sources import retry_deadline

TIMEOUT = 6
MIN_INTERVAL = 15
MAX_BYTES = 256 * 1024
PREVIEW_SECONDS = 120
MAX_PREVIEWS = 64
DOI = re.compile(r"10\.[0-9]{4,9}/[-._;()/:A-Za-z0-9]{1,220}")
PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]+)?")
DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,6})?")
CURRENCY = re.compile(r"[A-Z]{3}")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
MINUTE = re.compile(DATE.pattern + r"T[0-9]{2}:[0-9]{2}")
WEATHER_FIELDS = ("temperature_2m", "relative_humidity_2m", "wind_speed_10m")


def identifier(value, pattern, limit):
    if type(value) is not str or len(value) > limit or not pattern.fullmatch(value):
        raise ValueError
    return value


def decimal_input(value, minimum, maximum):
    number = Decimal(identifier(value, DECIMAL, 20))
    if not minimum <= number <= maximum:
        raise ValueError
    return number


def crossref_target(params):
    doi = identifier(params["doi"], DOI, 240)
    if any(part in {"", ".", ".."} for part in doi.split("/")):
        raise ValueError
    return "/works/" + quote(doi, safe="/"), doi


def npm_target(params):
    package = identifier(params["package"], PACKAGE, 214)
    return "/" + quote(package, safe="@") + "/latest", package


GITHUB_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")
GITHUB_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*")
GITHUB_COMMIT = re.compile(r"[0-9a-f]{40}")
GITHUB_LIMIT = 32 * 1024


def github_repo_target(params):
    repo = identifier(params["repository"], GITHUB_REPO, 140)
    if repo.endswith(".git"):
        raise ValueError
    return f"/repos/{repo}", repo


def github_repo_record(payload, repo):
    if (type(payload) is not dict or payload["private"] is not False
            or type(payload["archived"]) is not bool or type(payload["full_name"]) is not str
            or payload["full_name"].lower() != repo.lower()
            or payload["html_url"] != "https://github.com/" + payload["full_name"]):
        raise ValueError
    branch = identifier(payload["default_branch"], re.compile(r"[A-Za-z0-9_./-]+"), 255)
    return {"repository": payload["full_name"], "default_branch": branch,
            "archived": payload["archived"], "language": display_text(payload.get("language"), 80)}, payload["html_url"]


def github_target(params):
    base, repo = github_repo_target(params)
    path = identifier(params["path"], GITHUB_PATH, 240)
    commit = identifier(params["commit"], GITHUB_COMMIT, 40)
    if any(part.lower().endswith((".pem", ".key", ".env", ".p12"))
           for part in path.split("/")):
        raise ValueError
    return f"{base}/contents/{path}?ref={commit}", (repo, path, commit)


def github_record(payload, inputs):
    repo, path, commit = inputs
    base = f"https://github.com/{repo}"
    suffix = f"/blob/{commit}/{path}"
    citation = base + suffix
    if (type(payload) is not dict or payload["type"] != "file" or payload["path"] != path
            or type(payload["html_url"]) is not str or not payload["html_url"].endswith(suffix)
            or payload["html_url"].removesuffix(suffix).lower() != base.lower()
            or payload["encoding"] != "base64"
            or "submodule_git_url" in payload or "target" in payload
            or type(payload["size"]) is not int or payload["size"] < 0
            or type(payload["content"]) is not str):
        raise ValueError
    if payload["size"] > GITHUB_LIMIT:
        raise Problem(502, "public_response_limit")
    raw = b64decode(payload["content"].replace("\n", ""), validate=True)
    # Git's blob identifier covers the header and exact bytes, including line endings.
    blob = sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
    if len(raw) != payload["size"] or blob != payload["sha"]:
        raise ValueError
    text = raw.decode("utf-8")
    if any(not c.isprintable() and c not in "\n\r\t" for c in text):
        raise ValueError
    return {"repository": repo, "path": path, "commit": commit, "blob": blob,
            "bytes": len(raw), "text": text}, citation


def weather_target(params):
    latitude = decimal_input(params["latitude"], -90, 90)
    longitude = decimal_input(params["longitude"], -180, 180)
    return "/v1/forecast?" + urlencode({
        "latitude": format(latitude, "f"),
        "longitude": format(longitude, "f"),
        "current": ",".join(WEATHER_FIELDS),
        "timezone": "GMT",
        "temperature_unit": "celsius",
        "wind_speed_unit": "kmh",
    }), None


def currency_target(params):
    base = identifier(params["base"], CURRENCY, 3)
    target = identifier(params["quote"], CURRENCY, 3)
    if base == target:
        raise ValueError
    amount = decimal_input(params["amount"], 0, 999_999_999_999)
    return f"/v2/rate/{base.lower()}/{target.lower()}", (base, target, amount)


def display_text(value, limit):
    if type(value) is not str:
        return None
    cleaned = "".join(" " if unicodedata.category(char).startswith("C") else char
                      for char in value[:limit])
    return " ".join(cleaned.split()) or None


def crossref_record(payload, doi):
    record = payload["message"]
    if identifier(record["DOI"], DOI, 240).lower() != doi.lower():
        raise ValueError
    titles = record.get("title")
    journal = record.get("container-title")
    venue = display_text(journal[0], 160) if isinstance(journal, list) and journal else None
    published = record.get("published")
    parts = published.get("date-parts") if isinstance(published, dict) else None
    year = parts[0][0] if (isinstance(parts, list) and parts and
                            isinstance(parts[0], list) and parts[0]) else None
    return {
        "doi": doi,
        **({"venue": venue} if venue else {}),
        "title": display_text(titles[0], 300) if isinstance(titles, list) and titles else None,
        "publication_year": year if type(year) is int and 1 <= year <= 9999 else None,
    }, "https://doi.org/" + quote(doi, safe="/")


def npm_record(record, package):
    if record["name"] != package:
        raise ValueError
    engines = record.get("engines")
    node = engines.get("node") if isinstance(engines, dict) else None
    if type(node) is not str or not re.fullmatch(r"[0-9.xXv<>=~^*| +-]{1,96}", node):
        node = None
    return {
        **({"declared_node": node} if node else {}),
        "package": package,
        "latest_version": identifier(record["version"], VERSION, 128),
        "declared_license": display_text(record.get("license"), 160),
    }, "https://www.npmjs.com/package/" + quote(package, safe="@/")


def number(value, minimum, maximum):
    if type(value) not in (int, Decimal) or not minimum <= value <= maximum:
        raise ValueError
    return value


def weather_record(record, _):
    current = record["current"]
    units = record["current_units"]
    stamp = identifier(current["time"], MINUTE, 16)
    if (record["utc_offset_seconds"] != 0
            or tuple(units[field] for field in WEATHER_FIELDS) != ("°C", "%", "km/h")):
        raise ValueError
    return {
        "model_time": datetime.fromisoformat(stamp).replace(tzinfo=UTC).isoformat(),
        "temperature_c": float(number(current["temperature_2m"], -150, 100)),
        "relative_humidity_percent": float(number(current["relative_humidity_2m"], 0, 100)),
        "wind_speed_kmh": float(number(current["wind_speed_10m"], 0, 1000)),
    }, "https://open-meteo.com/"


def currency_record(record, inputs):
    base, target, amount = inputs
    if (record["base"], record["quote"]) != (base, target):
        raise ValueError
    rate = Decimal(number(record["rate"], Decimal("1e-30"), Decimal("1e30")))
    if len(rate.as_tuple().digits) > 24:
        raise ValueError
    rate_date = identifier(record["date"], DATE, 10)
    with localcontext(Context(prec=60)):
        converted = amount * rate
    return {
        "base": base, "quote": target, "rate_date": date.fromisoformat(rate_date).isoformat(),
        "rate": str(rate), "amount": str(amount), "converted": format(converted, "f"),
    }, "https://frankfurter.dev/"


@dataclass(frozen=True)
class Source:
    host: str
    fields: frozenset[str]
    target: Callable[[dict], tuple[str, object]]
    project: Callable[[dict, object], tuple[dict, str]]


SOURCES = {
    "github-repo": Source("api.github.com", frozenset({"repository"}), github_repo_target, github_repo_record),
    "github": Source("api.github.com", frozenset({"repository", "path", "commit"}), github_target, github_record),
    "crossref": Source("api.crossref.org", frozenset({"doi"}), crossref_target, crossref_record),
    "npm": Source("registry.npmjs.org", frozenset({"package"}), npm_target, npm_record),
    "open-meteo": Source("api.open-meteo.com", frozenset({"latitude", "longitude"}),
                         weather_target, weather_record),
    "frankfurter": Source("api.frankfurter.dev", frozenset({"base", "quote", "amount"}),
                          currency_target, currency_record),
}


class PublicIntelligence:
    def __init__(self, enabled):
        self.enabled = enabled
        self.lock = Lock()
        self.next_request = {}
        self.previews = {}

    @classmethod
    def from_env(cls):
        setting = os.getenv("SORA_PUBLIC_API_SOURCES", "")
        enabled = frozenset(setting.split(",")) if setting else frozenset()
        if enabled - SOURCES.keys():
            raise ValueError("Invalid SORA_PUBLIC_API_SOURCES")
        return cls(enabled)

    def status(self):
        return {"sources": [
            {"source": name, "host": source.host, "parameters": sorted(source.fields),
             "status": "enabled_unprobed" if name in self.enabled else "disabled"}
            for name, source in SOURCES.items()
        ]}

    def preview(self, intent, session):
        if intent is None:
            return {"status": "no_match"}
        name, params, help_text = intent
        source = SOURCES[name]
        if name not in self.enabled:
            return {"status": "disabled", "source": name, "host": source.host}
        try:
            if params is None:
                raise ValueError
            source.target(params)
        except ValueError:
            return {"status": "clarify", "message": help_text}
        # Store only validated inputs and the binding to the authenticated session.
        # No conversation context or result enters this in-memory approval store.
        ident = str(uuid4())
        binding = sha256(session.encode("ascii")).digest()
        with self.lock:
            now = monotonic()
            self.previews = {key: item for key, item in self.previews.items() if item[0] > now}
            if len(self.previews) >= MAX_PREVIEWS:
                del self.previews[next(iter(self.previews))]
            self.previews[ident] = (now + PREVIEW_SECONDS, binding, name, params)
        return {"status": "approval_required", "approval_id": ident, "source": name,
                "host": source.host, "parameters": params}

    def execute_preview(self, engine, body, session, authorize):
        if (body.keys() != {"approval_id", "approve"} or body["approve"] is not True
                or type(body["approval_id"]) is not str):
            raise Problem(403, "public_source_approval_required")
        ident = body["approval_id"]
        binding = sha256(session.encode("ascii")).digest()
        with self.lock:
            preview = self.previews.get(ident)
            if preview is None or preview[0] <= monotonic() or preview[1] != binding:
                raise Problem(409, "public_approval_expired")
            _, _, name, params = self.previews.pop(ident)
        return self.lookup(engine, {"source": name, "approved_source": name, "parameters": params},
                           authorize)

    def lookup(self, engine, body, authorize):
        name = body.get("source")
        if type(name) is not str or name not in SOURCES:
            raise Problem(400, "unknown_public_source")
        if body.get("approved_source") != name:
            raise Problem(403, "public_source_approval_required")
        if name not in self.enabled:
            raise Problem(404, "public_source_disabled")
        source = SOURCES[name]
        params = body.get("parameters")
        if (body.keys() != {"source", "parameters", "approved_source"}
                or type(params) is not dict or params.keys() != source.fields):
            raise Problem(400, "invalid_public_lookup")
        try:
            path, inputs = source.target(params)
        except ValueError:
            raise Problem(400, "invalid_public_lookup") from None

        with engine.read_only_control(TIMEOUT, authorize) as control:
            # Both GitHub reads share the anonymous limit for the same host.
            throttle = source.host
            with self.lock:
                now = monotonic()
                if now < self.next_request.get(throttle, 0):
                    raise Problem(429, "public_source_cooldown")
                self.next_request[throttle] = now + MIN_INTERVAL
            payload = self.fetch(name, source.host, path, control)
            try:
                record, citation = source.project(payload, inputs)
            except (KeyError, TypeError, ValueError, ArithmeticError):
                raise Problem(502, "invalid_public_response") from None
            reason = control.complete()
            if reason == "server_shutdown":
                raise Problem(503, "draining")
            if reason:
                raise Problem(504, "public_source_timeout")
            return {"source": name, "source_url": citation, "untrusted": True,
                    "retrieved_at": datetime.now(UTC).isoformat(), "record": record}

    def fetch(self, name, host, path, control):
        watchdog = PhaseDeadline(control)
        try:
            watchdog.set("public_lookup", TIMEOUT)
            with public_connection(host, control) as conn:
                conn.request("GET", path, headers={
                    "Accept": "application/json",
                    "User-Agent": "SORA-PublicIntelligence/1.0 (https://github.com/ztrace054-x/My_Agent)",
                })
                with conn.getresponse() as response:
                    retry = response.getheader("Retry-After")
                    limited = response.status == 429 or (
                        host == "api.github.com" and response.status == 403
                        and (response.getheader("X-RateLimit-Remaining") == "0" or bool(retry)))
                    if limited or (response.status == 503 and retry):
                        now = time()
                        seconds = retry_deadline(response, now) - now
                        with self.lock:
                            self.next_request[host] = monotonic() + seconds
                    if response.status == 503:
                        raise Problem(503, "public_source_unavailable")
                    if limited:
                        raise Problem(429, "public_source_rate_limited")
                    if host == "api.github.com" and response.status == 403:
                        raise Problem(403, "github_access_denied")
                    if response.status == 404:
                        raise Problem(404, "public_record_not_found")
                    if response.status in (400, 422):
                        raise Problem(422, "public_source_rejected_lookup")
                    if response.status != 200:
                        raise Problem(502, "public_source_http_error")
                    if (response.headers.get_content_type() != "application/json"
                            or response.getheader("Content-Encoding", "identity").lower() != "identity"):
                        raise Problem(502, "invalid_public_response")
                    body = response.read(MAX_BYTES + 1)
            control.check()
            if len(body) > MAX_BYTES:
                raise Problem(502, "public_response_limit")
            return json.loads(body, parse_float=Decimal, object_pairs_hook=unique_object,
                              parse_constant=reject_constant)
        except (OSError, http.client.HTTPException, ValueError, ArithmeticError,
                RecursionError, ProviderFailure) as error:
            if control.reason == "server_shutdown":
                raise Problem(503, "draining") from None
            if isinstance(error, TimeoutError) or control.remaining() <= 0:
                raise Problem(504, "public_source_timeout") from None
            if isinstance(error, (ValueError, ArithmeticError, RecursionError)):
                raise Problem(502, "invalid_public_response") from None
            raise Problem(502, "public_source_unavailable") from None
        finally:
            watchdog.close()
