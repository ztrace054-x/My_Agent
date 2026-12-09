# Compare installed dependency evidence with versioned advisories

**Evidence:** Identify ecosystem, package, resolved version and direct or transitive status from the supplied lockfile or inventory. For an exact advisory identifier, compare documented affected and fixed ranges, source dates and product identity; surface conflicting sources.

**Decision:** A name match is not applicability. Distinguish unresolved versions, missing advisory coverage and documented fixes. Prefer a cited compatible upgrade or mitigation and offline lockfile/test verification; do not fetch or install packages.

Use exact excerpts only. If supports are incomplete or disagree, use partial, conflict, or insufficient as appropriate. Only use approved evidence. Do not run tools, probe targets, or give reproduction instructions.
