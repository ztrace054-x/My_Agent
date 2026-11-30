# SORA Phase 1 — UI and chat management

The TypeScript/CSS chat interface now uses a calm light palette, SORA branding, a compact sidebar, clear conversation titles, last-activity dates, responsive navigation, and a fixed composer. Message rendering supports escaped text, headings, bold, inline code, fenced code, lists, and block quotes. It is intentionally a small formatter, not a complete Markdown implementation.

New chat, history, streaming, cancellation, and the existing provider context-consent prompt are retained. Other workspace pages remain accessible. Attachments remain local-only and the Knowledge Base remains unconnected.

## Management API

The existing same-origin POST API is extended, retaining the X-MY-Agent header requirement:
- `conversations/{id}/rename`: `{ "title": "A title" }`, trimmed, nonempty, at most 100 characters.
- `conversations/{id}/delete`: `{}`, removes the conversation, its messages, and message events in one SQLite transaction. Returns 409 while a message is streaming.

No migration, new database, provider change, or dependency is required. The list includes an `updated` field computed from message timestamps, with creation time as fallback. First-message automatic naming preserves a manually assigned title. There is no bulk deletion.

The deletion dialog names the conversation, explains permanence, starts focus on Cancel, and preserves the conversation if the request fails. A confirmed deletion updates local state even if the subsequent list refresh fails. Native dialogs provide focus containment and Escape cancellation.

## Verification

Backend: run the project's Python environment with `python -m pytest -q` from the repository root. This includes restart persistence, transaction cleanup, retained other chats, invalid titles, origin/header checks, active-stream protection, and manual title preservation.

Frontend: from `web`, run `node build.mjs`, `node --test mock.test.mjs`, and `node --check dist/app.js`. No lint or static typecheck command is configured.

Browser: with Playwright available to Node, start `python web/qa/phase1_server.py` from the repository root, then run `node web/qa/phase1.mjs`. It requires port 8002 to report model `fixture`, uses disposable conversations, and writes screenshots to `/tmp/sora-phase1-qa` (override with SORA_QA_OUTPUT). It must never be pointed at a real conversation database. Tests cover creation, streaming, rename/reload, switching, deletion cancel/error/retry/reload, open failure with draft preservation, cancellation, safe message formatting, mobile navigation, and 320/390/768/1440 widths.

## Scope

This is a local feature checkout. The original running Gemini service has not been replaced or restarted. The separate preview uses synthetic responses and a separate QA database. No GitHub push or deployment was performed. Provider code, engine, credentials, system prompts, RAG, knowledge base, long-term memory, tool registry, agent autonomy, and cybersecurity behavior were not modified. See PHASE2_HANDOFF.md for the explicitly deferred work.
