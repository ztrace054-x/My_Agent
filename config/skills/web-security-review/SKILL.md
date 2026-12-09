# Review browser-facing application controls

**Evidence:** Map each supplied browser-facing surface to the relevant server-side or browser control. Prioritize output encoding by context, cookie attributes, cross-origin policy, and state-changing requests. Select quotes identifying the route or component and the actual configuration or implementation.

**Decision:** Separate an absent excerpt from a missing control. Prefer documented fixes such as context-appropriate encoding, restrictive origins, and safe cookie defaults, with offline regression criteria.

Use exact excerpts only. If supports are incomplete or disagree, use partial, conflict, or insufficient as appropriate. Only use approved evidence. Do not run tools, probe targets, or give reproduction instructions.
