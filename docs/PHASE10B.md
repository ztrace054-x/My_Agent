# Phase 10B local conversation engine

## Start on Linux

Use CPython 3.12.14 or a compatible Python 3.12 installation. The conversation server and the shipped browser assets require only the Python standard library. Extract the ZIP, open its top-level directory, and run:

```sh
python3 -m app.conversation.server
```

Open http://127.0.0.1:8001 in Chrome. Stop with Ctrl+C. The original Python CLI and review daemon retain their own dependencies and startup commands. They can run independently of the chat service.

## Configure real inference

Set the following variables privately in the **server process environment**. The server does not read a .env file automatically. For an interactive Bash session, set the URL and model to the exact values supplied by your inference provider. Use a base URL ending in its API version, for example https://api.openai.com/v1. The server adds /chat/completions. HTTPS is required for remote destinations. Plain HTTP is allowed only for a loopback provider. Redirects are disabled.

```bash
read -r -p 'Provider display name: ' MY_AGENT_PROVIDER
read -r -p 'API base URL: ' MY_AGENT_BASE_URL
read -r -p 'Model identifier: ' MY_AGENT_MODEL
read -rs -p 'Provider API key: ' MY_AGENT_API_KEY
echo
export MY_AGENT_PROVIDER MY_AGENT_BASE_URL MY_AGENT_MODEL MY_AGENT_API_KEY
export MY_AGENT_TIMEOUT=30
python3 -m app.conversation.server
```

Choose the endpoint carefully. It receives the bearer credential and conversation context. Restart with different environment values to switch providers. Existing messages keep their provider and model identifiers. Timeout is 1–180 seconds. Missing settings display NOT CONFIGURED. A configured untested profile starts DISCONNECTED. A successful authenticated, nonempty, fully terminated text stream sets CONNECTED. Errors set ERROR. The backend does not spend tokens on periodic probes. Status reflects the most recent completed attempt in the current process. Automated fixtures use DEMO / MOCK. Production never falls back to fixture responses.

## Acceptance after owner configuration

In Chrome open New conversation, enter “Give one short greeting” and click Send. Check that text appears during generation, the provider status becomes CONNECTED and the reply survives a reload and a server restart. In browser developer tools the submission returns HTTP 202 and the events request has content type text/event-stream. Sending a real prompt may incur provider charges. Contents and credentials need not be shared for verification.

For a separate opt-in live API check, start the configured server, then run `python3 scripts/check_live_conversation.py --live` from the release root. It creates one durable synthetic conversation, requests a greeting, reads SSE through a terminal state and checks the persisted response. It prints only status, counts and IDs. A genuine endpoint and credential are prerequisites. This script verifies the API path. The Chrome check separately verifies the intended browser.

## API v1

Base path /api/v1. Every mutation requires Content-Type application/json and X-MY-Agent set to 1. Browser origins must match the local Host. Cross-origin preflight grants are unavailable. Allowlisted Hosts are localhost and 127.0.0.1 on the bound port.

| Method and path | Request | Result |
|---|---|---|
| GET /health | — | Service liveness and version |
| GET /provider | — | Display name, model, last inference status |
| POST /conversations | {} | 201 with stable UUID and title |
| GET /conversations | — | Conversation summaries, newest created first |
| GET /conversations/{id} | — | Summary and messages in database sequence order |
| POST /conversations/{id}/messages | text, request_id (canonical UUID) | 202 with assistant message ID |
| GET /messages/{id}/events | — | SSE data objects with delta, state and optional error |
| POST /messages/{id}/cancel | {} | Current terminal or active state |

A fresh events subscription replays the persisted assistant prefix and streams further deltas. Replace the previous view on reconnect. A terminal event may carry both the last delta and a terminal state. The stream ends on completed, failed, interrupted or cancelled. Closing the browser disconnects the subscriber. The bounded job continues independently, allowing reload recovery. Cancellation explicitly stops work locally and attempts to close the provider transport. A remote provider may already have consumed tokens.

A retry with the same conversation, UUID and text returns the same message ID. Reusing the UUID with different text or submitting a second active turn in the same conversation returns 409. Invalid input returns 400, missing records 404, oversized bodies 413, unavailable configuration 503, and saturation 429. Provider errors after acceptance arrive in SSE and persist with the assistant message. No raw upstream errors are returned. The limit is 4,000 characters per input and 64,000 characters per response. Up to eight active jobs are admitted per process.

## Persistence and authority

By default SQLite lives at ~/.local/share/my-agent/conversations.sqlite3. Override with MY_AGENT_DB pointing to a private local path. Normal startup uses umask 077. Data is stored in plaintext on the owner's machine. Use OS account isolation and encrypted storage where required. Local processes running under the same owner are trusted. This service is for one owner. Loopback binding and origin checks do not provide multi-user authentication.

The schema v1 migration runs in one transaction and sets PRAGMA user_version. Unknown versions fail closed. A Linux advisory lock excludes concurrent server instances sharing the database. User message, reserved assistant row, title and start event are committed together. Sequence numbers order messages. Completion and terminal audit metadata are transactional. Each received text chunk is appended durably. On restart, pending assistant rows become interrupted, keeping their partial text. Prior failed or interrupted pairs are excluded from future context. History input is bounded by turn order, 31 messages and 48,000 characters. Context limits are character based, not model token counts.

The API controller delegates to Engine. Store selects ordered context and owns transactions and metadata-only audit events. ProviderRouter selects the configured AIProvider and tracks observed health. ChatCompletions handles the upstream authenticated SSE connection. The empty tool registry, OwnerAuthorization protocol and ExecutionResult define a fail-closed extension point. No tool runner, approval mutation, scanning or RAG ingestion is connected. Model output is treated only as escaped display text. Attachments remain on-device. Managed service events use allowlisted structured logs. See [SORA operations](SORA_OPERATIONS.md).

The initial adapter targets the OpenAI Chat Completions text-stream contract. Multimodal, tool-call, provider-specific and reasoning-only streams are outside this milestone. No compatibility claim is made for untested providers. The documented upstream contract is https://platform.openai.com/docs/api-reference/chat/create.

## Reproduce deterministic checks

From the repository root run `python3 -m unittest discover -s tests -p test_conversation_engine.py`. These tests need no framework or key. With the existing offline Phase 09B test environment, run `python -m pytest -q -rs` for the combined suite. To repeat browser automation, launch `python3 web/qa/fixture_server.py` and a disposable local Chromium debugging session on port 9222. Run `node web/qa/conversation.mjs`. The fixture runner creates a temporary database and never contacts a provider. For ordinary use, start the production server without a browser debugging port.
