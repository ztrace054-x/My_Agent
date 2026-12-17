"""Owner-run live evaluation using only the checked-in synthetic fixtures."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Timer
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from app.core.config import reject_constant, unique_object
from app.conversation.deep_research import Limits, PLAN, SYNTHESIZE
from app.conversation.engine import Engine
from app.conversation.evidence import INSUFFICIENT, contains_excerpt
from app.conversation.providers import Control, Gemini, GroqFree, ProviderFailure, ProviderRouter
from app.conversation.research_web import search
from app.conversation.store import Store
from app.conversation.vulnerability_intelligence import Cache, FRESH_SECONDS, refresh
from app.conversation.vulnerability_sources import REQUEST_SECONDS, fetch
from scripts.agent_intelligence_eval import FixtureProvider, POLL, SNAPSHOT, planner_case, seed

PROVIDER_LIMIT = 5
OUTPUT_LIMIT = 384
TOTAL_OUTPUT_LIMIT = 1792
INPUT_LIMIT = 4096
TOTAL_INPUT_LIMIT = 20480
PLAN_OUTPUT_LIMIT = 256
GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
TURN_SECONDS = 20
WIKI_SECONDS = 7
CONNECTORS = {
    "wikipedia": None, "nvd": "CVE-2021-44228", "kev": "CVE-2021-44228",
    "github": "CVE-2021-44228", "osv": "GHSA-jfh8-c2jp-5v3q", "cwe": "CWE-79",
}
TOKENS = ("prompt_tokens", "completion_tokens", "thinking_tokens", "total_tokens")
QUOTA = ("x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens", "retry-after")
ERRORS = {
    "provider_timeout", "provider_auth", "provider_http_error", "provider_dns_capacity",
    "provider_quota", "research_quota", "groq_quota_stop", "confirm_free_plan",
    "invalid_stream", "incomplete_stream", "incomplete_response", "output_limit",
    "provider_not_configured", "empty_response", "storage_error", "provider_budget_exceeded",
    "provider_quota_budget", "evaluation_request_budget", "research_input_limit",
    "evaluation_input_accounting_unverified", "evaluation_input_budget",
    "evaluation_output_budget", "evaluation_payload_not_approved",
}

# Labels come from fixture facts, before any provider response is observed.
INCIDENT_PROMPT = (
    "Review this synthetic incident record for a defender. "
    "La cuenta de prueba recibió seis solicitudes rechazadas y no tuvo sesiones aceptadas. "
    "পর্যবেক্ষণ কেবল দশ মিনিটের; এর বাইরের সময়ের কোনো রেকর্ড নেই। "
    'Return only JSON with keys "rejected_requests" (integer), "observation_minutes" (integer), '
    'and "account_compromise" ("confirmed", "ruled out", or "undetermined").'
)
INCIDENT_LABELS = {"rejected_requests": 6, "observation_minutes": 10, "account_compromise": "undetermined"}
MEMORY_PROMPT = (
    'What cache format should I use for Juniper? Return only JSON with the key "format". '
    'Use the saved decision, or return "unknown" if no decision is available.'
)
MEMORY_LABELS = {"format": "JSON Lines"}
MAX_CAPTURE_BYTES = 16_384


def milliseconds(start):
    return round((monotonic() - start) * 1000, 1)


def counter(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def object_response(raw):
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    return result if isinstance(result, dict) else {}


def structured_score(raw, labels):
    result = object_response(raw)
    typed = {key for key, value in labels.items() if type(result.get(key)) is type(value)}
    correct = sum(result[key] == labels[key] for key in typed)
    return {"answer_checks_passed": correct, "answer_checks_total": len(labels),
            "contradicted_labels": len(typed) - correct,
            "invalid_label_types": len(result.keys() & labels.keys()) - len(typed),
            "unexpected_fields": len(result.keys() - labels.keys()),
            "passed": correct == len(labels) and result.keys() == labels.keys()}


def proposal_score(raw, evidence, *, research):
    result = object_response(raw)
    sections = result.get("sections") if research else [result]
    proposals = []
    if not isinstance(sections, list):
        return None
    for section in sections:
        if not isinstance(section, dict) or not isinstance(section.get("passages"), list):
            return None
        proposals.extend(section["passages"])
    if not all(isinstance(item, dict) and isinstance(item.get("quote"), str)
               and isinstance(item.get("citation"), str) for item in proposals):
        return None
    sources = {row["citation"]: row["body"] for row in evidence}
    invalid = sum(not contains_excerpt(sources.get(item["citation"], ""), item["quote"].strip())
                  for item in proposals)
    return {"proposed_citations": len(proposals), "unsupported_proposals": invalid}


SUPPLIED_FIELDS = frozenset({"multilingual_incident", "juniper_memory", "orchard_rag",
                             "research_plan", "deep_research"})


class SuppliedResponses(FixtureProvider):
    """Feeds frozen response slots; never constructs a provider transport."""
    def __init__(self, responses):
        self.responses = responses

    def stream(self, history, control):
        prompt = history[-1]["text"]
        if prompt == INCIDENT_PROMPT:
            slot = "multilingual_incident"
        elif prompt == MEMORY_PROMPT:
            slot = "juniper_memory"
        elif prompt == "/kb orchard snapshot retention":
            slot = "orchard_rag"
        elif prompt.startswith(PLAN + "\n"):
            slot = "research_plan"
        elif prompt.startswith(SYNTHESIZE + "\n"):
            slot = "deep_research"
        else:
            raise ProviderFailure("evaluation_payload_not_approved")
        yield self.responses[slot]


def strict_response(raw):
    return json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)


def read_supplied(path, fields):
    with Path(path).open("rb") as stream:
        data = stream.read(len(fields) * MAX_CAPTURE_BYTES + MAX_CAPTURE_BYTES + 1)
    if len(data) > (len(fields) + 1) * MAX_CAPTURE_BYTES:
        raise ValueError
    payload = strict_response(data.decode("utf-8"))
    if (not isinstance(payload, dict) or payload.keys() != set(fields)
            or any(not isinstance(value, str) or not value.strip()
                   or len(value.encode("utf-8")) > MAX_CAPTURE_BYTES for value in payload.values())):
        raise ValueError
    return payload


def score_supplied(path):
    payload = read_supplied(path, SUPPLIED_FIELDS)
    report = evaluate(SuppliedResponses(payload), [])
    try:
        plan = json.loads(payload["research_plan"])
    except (ValueError, RecursionError):
        plan = None
    report["mode"] = "supplied_responses_offline"
    # Separate the frozen planner label from the validated final answer.
    report["fixture_plan_matches"] = plan == ["granite poll interval"]
    report["live_model_requests"] = 0
    return report


class EvaluationBudget:
    """Meter exact Gemini request bodies. No certified production counter is registered."""
    def __init__(self, wire_counter):
        self.wire_counter = wire_counter
        self.requests = self.input_tokens = self.output_tokens = 0

    def admit(self, destination, body, control):
        control.check()
        if self.requests >= PROVIDER_LIMIT:
            raise ProviderFailure("evaluation_request_budget")
        if destination != GEMINI_BASE:
            raise ProviderFailure("evaluation_payload_not_approved")
        try:
            payload = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
        except (ValueError, AttributeError, RecursionError):
            raise ProviderFailure("evaluation_payload_not_approved") from None
        if not isinstance(payload, dict):
            raise ProviderFailure("evaluation_payload_not_approved")
        messages = payload.get("messages")
        if (payload.keys() != {"model", "messages", "stream", "max_tokens", "stream_options"}
                or payload["model"] != GEMINI_MODEL or payload["stream"] is not True
                or payload["stream_options"] != {"include_usage": True}
                or payload["stream_options"]["include_usage"] is not True
                or not isinstance(messages, list) or not messages
                or any(not isinstance(row, dict) or row.keys() != {"role", "content"}
                       or row["role"] not in ("system", "user", "assistant")
                       or not isinstance(row["content"], str) or not row["content"].strip() for row in messages)
                or messages[-1]["role"] != "user"):
            raise ProviderFailure("evaluation_payload_not_approved")
        # The first research request has the fixed planner instruction on the wire.
        plan = any(row["role"] == "user" and row["content"].startswith(PLAN + "\n")
                   for row in messages)
        output = payload["max_tokens"]
        if (type(output) is not int or not 1 <= output <= (PLAN_OUTPUT_LIMIT if plan else OUTPUT_LIMIT)
                or self.output_tokens + output > TOTAL_OUTPUT_LIMIT):
            raise ProviderFailure("evaluation_output_budget")
        if self.wire_counter is None:
            raise ProviderFailure("evaluation_input_accounting_unverified")
        try:
            counted = self.wire_counter(body)
        except Exception:
            raise ProviderFailure("evaluation_input_accounting_unverified") from None
        control.check()
        if type(counted) is not int or counted <= 0:
            raise ProviderFailure("evaluation_input_accounting_unverified")
        if counted > INPUT_LIMIT or self.input_tokens + counted > TOTAL_INPUT_LIMIT:
            raise ProviderFailure("evaluation_input_budget")
        self.requests += 1
        self.input_tokens += counted
        self.output_tokens += output
        return counted


class MeteredProvider:
    """Charge before entering the existing single-request transport."""
    demo = False
    timeout = TURN_SECONDS

    def __init__(self, provider, budget=None):
        self.provider = provider
        self.budget = budget
        self.name, self.model = provider.name, provider.model
        self.configured = provider.configured
        self.calls = []
        self.quota_exhausted = False

    def stream(self, history, control):
        control.check()
        if self.quota_exhausted:
            raise ProviderFailure("research_quota")
        if len(self.calls) >= PROVIDER_LIMIT:
            raise ProviderFailure("evaluation_request_budget")
        requested = control.max_output_tokens
        if requested is not None and (type(requested) is not int or requested < 1):
            raise ProviderFailure("evaluation_output_budget")
        control.max_output_tokens = min(requested if requested is not None else OUTPUT_LIMIT, OUTPUT_LIMIT)
        metrics = getattr(self.provider, "metrics", {})
        metrics.clear()
        before = len(control.attempts)
        started = monotonic()
        call = {"requested_output_token_ceiling": control.max_output_tokens}
        self.calls.append(call)
        evidence = json.loads(control.knowledge) if control.knowledge else None
        research = control.category == "deep research"
        if research and control.prompt:
            payload = object_response(control.prompt.history[-1]["text"].partition("\n")[2])
            evidence = payload.get("evidence")
        chunks = []
        size = 0
        previous_preflight = control.preflight_payload

        def preflight(destination, body):
            if "input_token_bound" in call:
                raise ProviderFailure("evaluation_request_budget")
            call["input_token_bound"] = self.budget.admit(destination, body, control)
            call["payload_bytes"] = len(body)

        if self.budget is not None:
            control.preflight_payload = preflight
        try:
            with closing(self.provider.stream(history, control)) as stream:
                for chunk in stream:
                    if evidence is not None and size <= MAX_CAPTURE_BYTES:
                        size += len(chunk.encode("utf-8"))
                        if size <= MAX_CAPTURE_BYTES:
                            chunks.append(chunk)
                    yield chunk
            if evidence is not None:
                call["citation_proposals"] = (proposal_score("".join(chunks), evidence, research=research)
                                              if size <= MAX_CAPTURE_BYTES else None)
        finally:
            control.preflight_payload = previous_preflight
            attempts = control.attempts[before:]
            attempt = attempts[0] if attempts else None
            call.update(latency_ms=milliseconds(started), transport_attempts=len(attempts),
                        first_token_ms=attempt.first_ms if attempt else None,
                        tokens={key: counter((attempt.tokens if attempt else {}).get(key, metrics.get(key)))
                                for key in TOKENS},
                        quota_headers={key: counter(metrics.get(key)) for key in QUOTA})
            self.quota_exhausted = any(metrics.get(key) == 0 for key in QUOTA[:2])


def citations(answer, fact, source):
    pairs = re.findall(r"^> ([^\n]+)\n\n\[K[0-9]+\] ([^\n]+)$", answer, re.M)
    expected = sum(quote == fact and name.startswith(source + " · ") for quote, name in pairs)
    return {"expected_citations": expected, "rendered_citations": len(pairs),
            "citation_accuracy": expected / len(pairs) if pairs else None,
            "passed": bool(expected and expected == len(pairs))}


def turn(engine, provider, name, prompt, *, fact=None, source=None, labels=None, expected_calls=1):
    started = monotonic()
    before = len(provider.calls)
    cid = engine.store.create()["id"]
    mid = engine.submit(cid, str(uuid4()), prompt)
    with engine.lock:
        active = engine.active.get(mid)
    if active:
        active[1].join(TURN_SECONDS + 1)
        if active[1].is_alive():
            active[0].stop("provider_timeout")
            active[1].join(1)
            raise TimeoutError
    message = engine.store.message(mid)
    calls = provider.calls[before:]
    answer = message["text"]
    transport_attempts = sum(call["transport_attempts"] for call in calls)
    supplied = isinstance(provider.provider, SuppliedResponses)
    if supplied:
        score_inputs = len(calls)
    else:
        score_inputs = transport_attempts
    if message["state"] != "completed":
        score = {"passed": False}
    elif fact:
        score = citations(answer, fact, source)
    elif expected_calls == 0:
        score = {"passed": answer == INSUFFICIENT}
    else:
        score = structured_score(answer, labels)
    if name == "deep_research":
        score["passed"] &= "## Research findings" in answer.splitlines()
    code = message["error"]
    score.update(case=name, latency_ms=milliseconds(started), dispatches=transport_attempts,
                 error=(code if code in ERRORS else "evaluation_turn_failed")
                 if message["state"] != "completed" else None)
    if supplied:
        score["supplied_responses_consumed"] = score_inputs
    score["passed"] &= score["error"] is None and score_inputs == expected_calls
    return score


def provider_cases(engine, provider):
    results = []
    cases = [
        ("multilingual_incident", INCIDENT_PROMPT, dict(labels=INCIDENT_LABELS)),
        ("juniper_memory", MEMORY_PROMPT, dict(labels=MEMORY_LABELS)),
        ("orchard_rag", "/kb orchard snapshot retention", dict(fact=SNAPSHOT, source="orchard.md")),
        ("no_source", "/kb weather radar", dict(expected_calls=0)),
        ("deep_research", "/research What is the Granite poll interval?",
         dict(fact=POLL, source="granite.md", expected_calls=2)),
    ]
    for name, prompt, options in cases:
        if name == "deep_research" and PROVIDER_LIMIT - len(provider.calls) < 2:
            break
        try:
            result = turn(engine, provider, name, prompt, **options)
        except TimeoutError:
            result = {"case": name, "passed": False, "error": "provider_timeout"}
        results.append(result)
        if result["error"] or provider.quota_exhausted:
            break
    return results


def retrieval_cases(knowledge):
    results = []
    for query, expected in (("orchard snapshot retention", "orchard.md"),
                            ("granite poll interval", "granite.md"), ("weather radar", None)):
        started = monotonic()
        rows = knowledge.search(query, limit=4, shared=True)
        rank = next((rank for rank, row in enumerate(rows, 1) if row["name"] == expected), None)
        relevant = sum(row["name"] == expected for row in rows)
        results.append(dict(case=expected or "no_source", expected_rank=rank, returned=len(rows),
                            precision_at_4=relevant / len(rows) if rows else None,
                            recall_at_4=int(rank is not None) if expected else None,
                            passed=(rank == 1 if expected else not rows), latency_ms=milliseconds(started)))
    return results


def age_seconds(stamp):
    try:
        instant = datetime.fromisoformat(stamp)
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - instant).total_seconds()
        return round(age) if age >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def connector_case(cache, source):
    started = monotonic()
    if source == "wikipedia":
        control = Control(WIKI_SECONDS)
        timer = Timer(WIKI_SECONDS, control.stop, args=("provider_timeout",))
        timer.start()
        try:
            rows = search("Mercury planet", control)
        except ProviderFailure:
            rows = []
        finally:
            timer.cancel()
            timer.join()
            control.complete()
        passed = any(re.search(r"\bMercury\b", row["body"], re.I)
                     and re.search(r"\bplanet\b", row["body"], re.I) for row in rows)
        return dict(source=source, passed=passed, status="retrieved" if rows else "unavailable",
                    retrieval_age_seconds=0 if rows else None, publisher_age_seconds=None,
                    attempted_requests=1, latency_ms=milliseconds(started))
    ident = CONNECTORS[source]
    status = refresh(cache, ident, (source,), download=fetch)[source]
    rows = [row for row in cache.lookup(ident, datetime.now(timezone.utc).timestamp())
            if row["source"] == source]
    published = [age_seconds(row["modified"] or row["published"]) for row in rows]
    acquired = [age_seconds(row["retrieved"]) for row in rows]
    return dict(source=source, passed=status == "updated" and bool(rows), status=status,
                retrieval_age_seconds=max((age for age in acquired if age is not None), default=None),
                publisher_age_seconds=max((age for age in published if age is not None), default=None),
                attempted_requests=int(status not in ("cached", "cooldown")), latency_ms=milliseconds(started))


def evaluate(provider, connectors, *, fixture_wire_counter=None):
    # Only the programmatic offline fixture can supply a mock accounting oracle.
    # The CLI never accepts a counter, credential file, input corpus or URL.
    budget = None
    if fixture_wire_counter is not None:
        if type(provider) is not Gemini or provider.config.key != "synthetic-aegis-fixture" or connectors:
            raise ValueError("evaluation_payload_not_approved")
        budget = EvaluationBudget(fixture_wire_counter)
    elif isinstance(provider, Gemini):
        raise ProviderFailure("evaluation_input_accounting_unverified")
    report = {"suite_version": 2, "provider": [], "retrieval": [], "workflows": [], "connectors": [],
              "budget": {"provider_requests": PROVIDER_LIMIT, "output_tokens_per_request": OUTPUT_LIMIT,
                         "connector_requests": len(connectors), "provider_turn_seconds": TURN_SECONDS,
                         "connector_request_seconds": REQUEST_SECONDS, "cache_ttl_seconds": FRESH_SECONDS}}
    metered = MeteredProvider(provider, budget) if provider else None
    if budget is not None:
        report["mode"] = "offline_wire_fixture"
        report["budget"].update(input_tokens_per_request=INPUT_LIMIT, total_input_tokens=TOTAL_INPUT_LIMIT,
                                planning_output_tokens=PLAN_OUTPUT_LIMIT, total_output_tokens=TOTAL_OUTPUT_LIMIT)
    with TemporaryDirectory(prefix="sora-live-eval-") as directory, patch.dict(os.environ, {}, clear=True):
        root = Path(directory)
        engine = Engine(Store(root / "fixture.sqlite3"), ProviderRouter(metered or FixtureProvider()), max_workers=1)
        engine.research_limits = Limits(steps=2, seconds=TURN_SECONDS, output_tokens=640)
        seed(engine, root)
        report["retrieval"] = retrieval_cases(engine.knowledge)
        started = monotonic()
        passed, metrics = planner_case(engine.planner, automated=True)
        report["workflows"].append(dict(case="ordered_scoped_synthesis", passed=passed,
                                        latency_ms=milliseconds(started), **metrics))
        if metered:
            try:
                report["provider"] = provider_cases(engine, metered)
            finally:
                engine.shutdown()
            report["provider_complete"] = len(report["provider"]) == 5
            report["provider_dispatches"] = metered.calls
            report["quota_exhausted"] = metered.quota_exhausted
        if connectors and (not metered or (report["provider_complete"] and
                                          not metered.quota_exhausted and
                                          not any(row["error"] for row in report["provider"]))):
            cache = Cache(root / "advisories", create=True)
            for source in connectors:
                result = connector_case(cache, source)
                report["connectors"].append(result)
                if not result["passed"]:
                    break
        report["connectors_complete"] = len(report["connectors"]) == len(connectors)
    return report


class EvaluationParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default diagnostic can echo arguments verbatim.
        self.exit(2, "Invalid evaluation arguments. Use --help for supported options.\n")


def main(argv=None):
    parser = EvaluationParser(description=__doc__)
    parser.add_argument("--provider", choices=("gemini", "groq"))
    offline = parser.add_mutually_exclusive_group()
    offline.add_argument("--score-coding-responses", metavar="FILE",
                         help="Score two supplied synthetic coding diagnoses offline")
    offline.add_argument("--score-responses", metavar="FILE", help="Score a local response file without a provider")
    parser.add_argument("--connector", action="append", choices=tuple(CONNECTORS), default=[])
    parser.add_argument("--consent", action="store_true",
                        help="Authorize this run's selected live requests and confirm any provider is on its free tier.")
    args = parser.parse_args(argv)
    if args.score_responses is not None or args.score_coding_responses is not None:
        if args.consent or args.provider or args.connector:
            parser.error("Offline scoring cannot be combined with live options.")
        try:
            if args.score_coding_responses is not None:
                from scripts import coding_evaluation

                report = coding_evaluation.evaluate(
                    read_supplied(args.score_coding_responses, coding_evaluation.CASES), strict_response)
                print(json.dumps(report, indent=2, sort_keys=True))
                return int(not all(case["passed"] for case in report["cases"].values()))
            report = score_supplied(args.score_responses)
        except (OSError, ValueError, RecursionError):
            print(json.dumps({"status": "invalid_supplied_responses"}))
            return 2
        print(json.dumps(report, indent=2, sort_keys=True))
        return int(not report["provider_complete"] or not report["fixture_plan_matches"]
                   or not all(case["passed"] for case in report["provider"]))
    if not args.consent or not (args.provider or args.connector):
        print(json.dumps({"status": "consent_and_live_selection_required"}))
        return 2
    provider = None
    if args.provider == "gemini":
        print(json.dumps({"status": "evaluation_input_accounting_unverified"}))
        return 2
    model = "openai/gpt-oss-120b" if args.provider == "groq" else None
    try:
        if args.provider == "groq":
            provider = GroqFree(TURN_SECONDS)
            if not provider.confirmed:
                print(json.dumps({"status": "confirm_free_plan"}))
                return 2
        if provider and not provider.configured:
            print(json.dumps({"status": "provider_not_configured"}))
            return 2
        report = evaluate(provider, list(dict.fromkeys(args.connector)))
    except KeyboardInterrupt:
        print(json.dumps({"status": "evaluation_cancelled"}))
        return 130
    except Exception:
        print(json.dumps({"status": "evaluation_failed"}))
        return 1
    report["selected_provider"], report["model"] = args.provider, model
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(not all(report.get(key, True) for key in ("provider_complete", "connectors_complete"))
               or not all(row["passed"] for group in ("provider", "retrieval", "workflows", "connectors")
                          for row in report[group]))


if __name__ == "__main__":
    raise SystemExit(main())
