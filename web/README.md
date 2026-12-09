# SORA workspace

From the release root, start `python3.12 -m app.conversation.server` (or
`python3.12 web/serve.py`) and open http://127.0.0.1:8001. Pull the lamp cord
and enter the existing owner password. Sign-out revokes the session on the
server. The workspace uses same-origin APIs and self-hosted fonts. Shipped
assets run without Node.

- **AI Chat** opens saved conversations, streams replies, and can stop an
  active turn. Enter submits and Shift+Enter inserts a line break. Reopen an
  in-flight conversation to reconnect. Use **Help → Chat history** at narrow
  widths. Cloud providers require explicit context approval before sending.
- **Models** switches among server-configured providers and models for new
  turns. Reasoning adds an instruction to the turn. Independent model slots
  per mode are unavailable.
- **Knowledge Base** uploads, searches, and deletes approved local documents.
  Sharing is opt-in. Use `/kb <question>` for cited answers from shared
  documents and **Deep Research** for bounded, cited research. English
  Wikipedia search depends on the server's `SORA_RESEARCH_WEB` setting.
- **Workspaces** supports Penetration Testing and Bug Bounty records,
  registered targets, written authorization and Rules of Engagement, scope
  checks, plans, findings, and audit history. Choose a suggested target or
  paste its ID from Workspace records. Resolve project context here to
  inspect notes and scoped memory, optionally with shared Knowledge Base
  matches. Review findings and attach text evidence in **Findings**.
- Voice, automated finding analysis, and active target testing are unavailable.
  Workspace context is resolved separately from chat.

See [Deep Research](../docs/SORA_DEEP_RESEARCH.md) and
[Security Workspaces](../docs/SORA_SECURITY_WORKSPACES.md) for backend behavior.

## Development and integration QA

Use Node 24.22.3. Run `npm run build` and `npm test` from `web/`. The build
strips TypeScript annotations and copies the stylesheet, markup, and font assets.
Fonts are Manrope and Hind Siliguri, with the applicable SIL Open Font Licenses
included. The text-only release bundle stores font files in base64. The server
serves their decoded bytes under the same-origin font content policy.

For the browser integration check, run `python3.12 web/qa/fixture_server.py`
from the repository root as a non-root user with the Python test environment. Start a separate
Chromium profile with local remote debugging enabled on port 9222. Run
`node web/qa/conversation.mjs` from the repository root. Override
`SORA_QA_PORT` and `SORA_QA_DEBUG_PORT` when using other ports. This runs
against a temporary database, fixture providers, and a one-file local inspection grant.
