# HTTP method semantics and retries

A safe method asks for a read. Repeating an idempotent request has the same intended server effect as making it once. Incidental logging can still occur on every attempt. A lost response leaves completion uncertain. Check authorization and the operation budget independently before any repeat.

Source — Fielding, Nottingham and Reschke, RFC 9110 sections 9.2.1 and 9.2.2, June 2022. https://www.rfc-editor.org/rfc/rfc9110.html
