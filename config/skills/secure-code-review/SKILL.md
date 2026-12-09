# Review supplied code excerpts for defensive fixes with precise provenance

**Evidence:** Trace data and control boundaries through the provided code: input, transformation, control, and destination. Select quotes with file/symbol or revision provenance. Separate confirmed implementation behavior from inferred impact; use a CWE category only when the root cause is supported.

**Decision:** Prefer the smallest preventive fix and an offline regression assertion over broad rewrites. Do not infer application-wide absence, deploy state, or exploitability from a snippet.

Use exact excerpts only. If supports are incomplete or disagree, use partial, conflict, or insufficient as appropriate. Only use approved evidence. Do not run tools, probe targets, or give reproduction instructions.
