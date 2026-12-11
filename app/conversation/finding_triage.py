"""Read-only advisory applicability and correlation for authenticated evidence reports."""
from collections import defaultdict

from app.security.redaction import redact_evidence

from .advisory_versions import matches, release
from .vulnerability_intelligence import INACTIVE_STATUS, MAX_IDS, cached_advisories
from .vulnerability_records import IDENTIFIERS, SOURCE_NAMES, identifier

MAX_CORRELATIONS = 12
MAX_COMPONENTS = 12


def advisory_ids(text):
    hits = sorted((match.start(), identifier(match[0]))
                  for family, pattern in IDENTIFIERS.items() if family != "CWE"
                  for match in pattern.finditer(text))
    return list(dict.fromkeys(value for _, value in hits))[:MAX_IDS]


def imported_observation(finding, evidence):
    data = evidence["data"]
    if "artifact_import" not in data or "artifact_format" not in data:
        return None
    text = finding["data"]["title"] + "\n" + finding["data"]["description"] + "\n" + data["text"]
    return dict(finding=finding["id"], evidence=evidence["id"], imported_at=evidence["created"],
                artifact_import=data["artifact_import"], format=data["artifact_format"],
                sha256=data["sha256"], identifiers=advisory_ids(redact_evidence(text)),
                component=data.get("component"))


def identity(details):
    return details["ecosystem"], details["name"]


def component_key(details):
    ecosystem, name = identity(details)
    version = release(ecosystem, details["version"]) or details["version"]
    return ecosystem, name, version


def active(row):
    return row["status"].casefold() not in INACTIVE_STATUS


def source_key(row):
    return f'{row["source"]}:{row["id"]}'


def version_result(row, details):
    rules = [rule for rule in row.get("version_rules", ()) if identity(rule) == identity(details)]
    ecosystem, version = details["ecosystem"], details["version"]
    comparisons = [matches(ecosystem, version, rule["checks"]) for rule in rules]
    complete = row.get("version_rules_complete") and all(check is not None for check in comparisons)
    if not active(row):
        return "inactive_advisory", []
    if True in comparisons:
        fixes = []
        if complete:
            for rule, match in zip(rules, comparisons):
                fixed = rule["fixed"]
                if (match and fixed and release(ecosystem, fixed) > release(ecosystem, version)
                        and all(matches(ecosystem, fixed, other["checks"]) is False for other in rules)):
                    fixes.append(fixed)
        return "potentially_affected", list(dict.fromkeys(fixes))
    if comparisons and complete:
        return "outside_reported_ranges", []
    return "indeterminate", []


def correlate(own, other, anchors, expected):
    aliases = set(anchors)
    formats = {item["format"] for item in own}
    fingerprints = {item["sha256"] for item in own}
    results = []
    for row in other:
        shared_ids = sorted(aliases.intersection(row["identifiers"]))
        component_match = row["component"] is not None and identity(row["component"]) in expected
        if not shared_ids and not component_match:
            continue
        different_format = bool(formats) and row["format"] not in formats
        results.append(row | dict(shared_identifiers=shared_ids, component_match=component_match,
                                  different_format=different_format,
                                  repeated_text=row["sha256"] in fingerprints))
    results.sort(key=lambda row: (bool(row["shared_identifiers"]), row["different_format"]), reverse=True)
    return results


def relevance(identifiers, advisories, components, outside, conflict, inactive, complete):
    signals = []
    if conflict:
        signals.append("Conflicting version observations or advisory results need owner reconciliation.")
    if outside:
        signals.append("An observed version falls outside a cached source's reported ranges. Check the deployed build and vendor backports.")
    if inactive:
        signals.append("A cached source withdrew or rejected an advisory. Check the remaining sources before closing.")
    if not identifiers:
        signals.append("No specific advisory identifier was found in this finding or its evidence.")
    elif not advisories:
        signals.append("No current exact-ID advisory is available in the local cache.")
    if not components:
        signals.append("No matching component and version observation was available.")
    if not complete:
        signals.append("The evidence or triage candidate limit was reached. Additional observations may change this assessment.")
    return signals


def assess(finding, own_evidence, own_imports, other_imports, review, complete):
    description = finding["data"]["title"] + "\n" + finding["data"]["description"]
    identifiers = advisory_ids(redact_evidence(description + "\n" + "\n".join(own_evidence)))
    advisories = cached_advisories(identifiers)
    active_rows = [row for row in advisories if active(row)]
    aliases = sorted(set(identifiers).union(*(set(row["aliases"]) | {row["id"]} for row in active_rows)))
    expected = {identity(item["component"]) for item in own_imports if item["component"]}
    expected.update(identity(rule) for row in active_rows for rule in row.get("version_rules", ()))
    related = correlate(own_imports, other_imports, aliases, expected)
    complete = complete and len(related) <= MAX_CORRELATIONS
    related = related[:MAX_CORRELATIONS]

    components = defaultdict(list)
    for row in [*own_imports, *related]:
        if details := row["component"]:
            components[component_key(details)].append(row)
    complete = complete and len(components) <= MAX_COMPONENTS
    components = dict(list(components.items())[:MAX_COMPONENTS])
    versions = defaultdict(set)
    for ecosystem, name, version in components:
        versions[(ecosystem, name)].add(version)
    conflict = any(len(values) > 1 for values in versions.values())

    results, recommendations, potential_ids = [], [], set()
    public_ids, compared_ids = set(), set()
    outside = withheld = False
    for observations in components.values():
        details = observations[0]["component"]
        outcomes = defaultdict(set)
        comparable = [row for row in active_rows if any(
            identity(rule) == identity(details) for rule in row.get("version_rules", ()))]
        candidate_checks = {}
        for row in comparable:
            status, fixes = version_result(row, details)
            for identifier in row["matched_identifiers"]:
                outcomes[identifier].add(status)
            evidence_ids = [item["evidence"] for item in observations]
            result = dict(advisory=source_key(row), status=status, component=details, evidence=evidence_ids)
            results.append(result)
            if status == "potentially_affected":
                potential_ids.update(row["matched_identifiers"])
                if any(item["component"]["exposure"] == "public" for item in observations):
                    public_ids.update(row["matched_identifiers"])
                for value in fixes:
                    if value not in candidate_checks:
                        patched = details | {"version": value}
                        # A fix for one advisory need not be outside another
                        # cited advisory's ranges for the exact same package.
                        candidate_checks[value] = all(
                            version_result(source, patched)[0] == "outside_reported_ranges"
                            for source in comparable)
                    if candidate_checks[value]:
                        recommendations.append(result | {"fixed_version": value})
                    else:
                        withheld = True
        compared_ids.update(outcomes)
        outside |= any("outside_reported_ranges" in statuses for statuses in outcomes.values())
        conflict |= any({"potentially_affected", "outside_reported_ranges"} <= statuses
                        for statuses in outcomes.values())

    uncompared_ids = set(identifiers) - compared_ids
    if conflict:
        applicability = "conflicting_evidence"
    elif potential_ids:
        applicability = "potentially_affected"
    elif (outside and complete and not uncompared_ids
          and all(result["status"] == "outside_reported_ranges" for result in results)):
        applicability = "outside_reported_ranges"
    else:
        applicability = "indeterminate"
    risks = [row for row in active_rows if potential_ids.intersection(row["matched_identifiers"])]
    public_high = any(score["score"] is not None and score["score"] >= 7
                      for row in risks if public_ids.intersection(row["matched_identifiers"])
                      for score in row["scores"])
    kev = any(row["kev"] for row in risks)
    owner_outcome = review["outcome"] if review else "unreviewed"
    owner_risk = review.get("risk") if owner_outcome == "verified" else None
    if owner_outcome == "false_positive":
        priority = ("closed_by_owner", "The owner marked this evidence snapshot false positive.")
    elif owner_risk and owner_risk["score"] >= 7:
        priority = ("expedited", "The owner verified the finding and recorded a high or critical CVSS score.")
    elif applicability == "potentially_affected" and complete and (kev or public_high):
        priority = ("expedited", "The potentially affected advisory is in CISA KEV." if kev else
                    "A potentially affected component has reported public exposure and a high advisory CVSS score.")
    elif owner_outcome == "verified" or applicability == "potentially_affected":
        priority = ("prioritize_review", "The finding is owner-verified or has a potential affected-version match.")
    elif applicability == "outside_reported_ranges":
        priority = ("routine_review", "The observed version falls outside the comparable cached ranges.")
    else:
        priority = ("needs_evidence", "Resolve applicability or conflicting evidence before prioritizing remediation.")

    if owner_outcome == "false_positive":
        false_positive = "owner_confirmed"
    elif conflict:
        false_positive = "needs_reconciliation"
    elif complete and (applicability == "outside_reported_ranges" or (advisories and not active_rows)):
        false_positive = "possible_false_positive"
    elif complete and applicability == "potentially_affected":
        false_positive = "none_indicated"
    else:
        false_positive = "insufficient_evidence"

    signals = relevance(identifiers, advisories, components, outside, conflict,
                        len(active_rows) != len(advisories), complete)
    if withheld:
        signals.append("A source-listed candidate was withheld because current cached ranges for this component "
                       "do not all place it outside reported affected versions.")
    if applicability == "indeterminate" and outside and uncompared_ids:
        signals.append("At least one cited advisory lacks a current comparable range for the observed components.")
    elif applicability == "indeterminate" and components and active_rows:
        signals.append("Cached data has no conclusive comparison for the observed component versions.")
    return dict(
        applicability=applicability, false_positive=false_positive,
        priority=dict(level=priority[0], reason=priority[1]),
        identifiers=identifiers, complete=complete,
        advisories=[dict(key=source_key(row), id=row["id"], source=SOURCE_NAMES[row["source"]],
                         url=row["url"], retrieved=row["retrieved"], modified=row["modified"],
                         active=active(row), kev=row["kev"], scores=row["scores"],
                         matched_identifiers=row["matched_identifiers"])
                    for row in advisories],
        observations=[item for observations in components.values() for item in observations],
        correlations=related, evaluations=results,
        review_signals=signals,
        recommendations=[] if conflict or not complete or owner_outcome == "false_positive" else recommendations[:8],
        next_step=("Validate a source-listed fixed version against the deployed build before planning an upgrade."
                   if recommendations and complete and not conflict and owner_outcome != "false_positive" else
                   "Review the recorded rationale before reopening." if owner_outcome == "false_positive" else
                   "Reconcile versions and advisory conditions with owner-approved inventory and vendor guidance."),
    )
