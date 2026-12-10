# SORA workspace

From the release root, start `python3.12 -m app.conversation.server` (or
`python3.12 web/serve.py`) and open http://127.0.0.1:8001. Pull the lamp cord
and enter the existing owner password. Sign-out revokes the session on the
server. The workspace uses same-origin APIs and self-hosted fonts. Shipped
assets run without Node.

- **Chat** opens to the welcome view after sign-in. Coding, Research, and
  Planning prepare editable drafts. Security opens the scoped Workspaces
  view. Use **Workspace navigation** to collapse the rail and **Chat history**
  to open, search, or start conversations at any width.
- Enter submits and Shift+Enter inserts a line break. Use **Stop** during an
  active turn or reopen an in-flight conversation to reconnect. Completed
  replies display Markdown headings, lists, tables, code blocks, citations,
  and HTTP(S) links. HTML and embedded images remain literal. Cloud providers
  require explicit context approval before sending.
- **Models** switches among server-configured providers and models for new
  turns. Reasoning adds an instruction to the turn. Independent model slots
  per mode are unavailable. **Provider recommendation** checks a standalone
  draft against local profiles and budgets. The preview does not contact a
  provider or change the selection.
- **Knowledge Base** uploads, searches, and deletes approved local documents.
  Sharing is opt-in. Use `/kb <question>` for cited answers from shared
  documents and **Deep Research** for bounded, cited research. English
  Wikipedia search depends on the server's `SORA_RESEARCH_WEB` setting.
  Indexed packs display their revision and eligibility. Retire a pack with
  the existing local Knowledge Base CLI.
- **Workspaces** supports Penetration Testing and Bug Bounty records,
  registered targets, written authorization and Rules of Engagement, scope
  checks, plans, findings, and audit history. Choose a suggested target or
  paste its ID from Workspace records. Resolve project context here to
  inspect notes and scoped memory, optionally with shared Knowledge Base
  matches. Review findings and attach text evidence in **Findings**. Report
  drafts link exported related observations back to their source findings.
- Automated finding analysis and active target testing are unavailable.
  Workspace context is resolved separately from chat.

See [Deep Research](../docs/SORA_DEEP_RESEARCH.md) and
[Security Workspaces](../docs/SORA_SECURITY_WORKSPACES.md) for backend behavior.

## Review tools in Workspaces

- **Private project review** reads recorded progress, next actions or decisions
  for one exact project slug or workspace ID. It stays outside chat. Record and
  edit plans through the [owner Memory CLI](../docs/SORA_PERSONAL_PLANNING.md).
- **Artifact review** previews supported documents, reports and opaque RGB PNGs.
  Local review is temporary. Import a report separately to attach evidence under
  a registered target's current scope. If the active model has an approved
  vision profile, review the selected PNG and destination before separately
  approving transmission. Model observations and interpretations are unverified.
- **Read-only MCP resources** lists the approved endpoints and pinned addresses
  for the selected workspace. Approve discovery and reads separately. Returned
  resource text is displayed literally. Configuration and revocation use the
  [existing owner setup](../docs/SORA_MCP.md).

Open **Conversation actions** by the transcript to find Chat help and skills
and, when available, private Memory and conversation management. Response-style
drafts use the same explicit Send and provider consent flow as typed messages.
The composer attachment button opens Knowledge Base for approved document upload.

## Voice in AI Chat

Open **Voice options** in the composer to select **English** or **বাংলা**. Hold the microphone button
with a pointer, Space, or Enter, then release to finish. Review and edit the
transcript in the message box before choosing Send. The same chat provider,
context approval, stream, and Stop control apply after you send the text.
The microphone stops after at most 30 seconds. Escape, leaving chat, or
losing page focus cancels the capture and discards unfinished dictation.

**Read last reply** in Voice options speaks the most recent completed assistant reply in the
open conversation. Press the same button again or Escape to stop. Playback
also stops when chat or the owner session closes. The language setting
selects a speech recognizer and voice. It does not translate messages.

Use an HTTPS or loopback origin. Dictation requires a browser with verified
on-device recognition, an installed language pack, and microphone permission.
Playback needs a device voice marked local for the selected language. These
capabilities are detected independently, and missing capabilities are disabled
in the composer. Install supported language packs and voices in the browser
or OS and reopen chat to check again. SORA does not install packs, capture or
store audio files, or offer external voice processing. Only text you send
becomes a chat message.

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
Voice checks inject browser speech doubles to exercise hold and release, draft
editing, language and local-service gating, permission denial, and playback
cancellation. They require neither microphone access nor an installed voice.
The capability checks use a scripted image provider, a scripted MCP exchange,
and local fixtures for artifact extraction, Memory, lifecycle and report links.
