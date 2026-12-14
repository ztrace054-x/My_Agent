# Owner-approved, read-only MCP

SORA is disabled for MCP unless the operator sets `SORA_MCP_ENABLED=yes`.
It never probes configured servers at startup. This is a narrow client for
[MCP 2025-11-25 lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle),
[Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
and [resources](https://modelcontextprotocol.io/specification/2025-11-25/server/resources).
It is not a general-purpose MCP host.

## Configure only a server you are authorized to use

Create the workspace first. Set `SORA_MCP_SERVERS` in the operator-controlled
process environment and restart SORA. Its value is a JSON array with at most
eight entries. This example is inert and uses a documentation hostname; replace
it with your actual approved server details before enabling MCP.

```json
[
  {
    "approve": true,
    "name": "handbook",
    "workspace": "00000000-0000-0000-0000-000000000001",
    "endpoint": "https://manuals.example.test/mcp",
    "ipv4": "<approved public IPv4>",
    "resources": ["urn:handbook:release-notes"]
  }
]
```

The endpoint must be canonical lowercase-host HTTPS on port 443 with a
simple absolute path and no userinfo, query, or fragment. The IP must be a
canonical public unicast IPv4 address. TLS still verifies the configured
hostname; SORA connects only to the supplied pin and never follows redirects.
Changes to the endpoint, pin, workspace or allowed resource list require new
approval; a stale catalog snapshot cannot be replayed against changed config.
If the pin no longer serves that hostname, correct the operator configuration
rather than weakening TLS validation.

Only exact, explicitly allowed URIs are eligible for reading (up to sixteen
per server). This subset accepts credential-free `urn:` and restricted
`https:` resource identifiers. An identifier is sent to the MCP endpoint
as data, never loaded as a URL or file. A server's listing cannot expand the
allowlist. Do not configure target systems for testing, or untrusted servers
that might implement side effects behind a read method.

Remote login is intentionally unsupported. No API keys, OAuth, arbitrary
headers or embedded credentials are accepted. SORA does not forward the
owner cookie, session credentials, private context, or workspace identifier.
Remove a server or disable MCP and restart to revoke the process configuration.

## Use the authenticated workspace API

In Workspaces, select a workspace and open **Read-only MCP resources**.
Each configured server shows its exact endpoint, pin and catalog snapshot.
Discovery and each URI read require their own approval. Refreshing the
catalog is a local read of the active server configuration.

Base path: `/api/v1/workspaces/<project>/mcp`. All routes require the existing
owner session; POST also requires the usual Origin and `X-MY-Agent: 1` checks.

| Method | Suffix | Result |
| --- | --- | --- |
| GET | none | Local configuration and exact snapshot for this workspace. No MCP traffic. |
| POST | `/discover` | Advertised resources/tools/prompts flags and the first resource page intersected with the local allowlist. |
| POST | `/read` | One matching, bounded and redacted text resource, returned as untrusted JSON data. |

For each POST, set `approve: true`, `server` to the selected local alias,
and `snapshot` to the exact value from the catalog. For `/read`, explicitly
include `uri`. Review the destination before submitting. A discovery approval
does not itself issue a read, and a read never triggers more reads.

Each approved action opens a fresh stateless exchange: `initialize`,
`notifications/initialized`, then at most one `resources/list` or
`resources/read`. It accepts JSON or bounded SSE for replies and rejects
session IDs, version changes and unsolicited requests. There is no legacy
transport, SSE reconnect, pagination, background refresh, subscriptions,
server installation, shell/stdio execution, tool call, sampling, or automatic
provider use. An advertised `tools: true` is information, not permission.
Server names, tool descriptions, icons, instructions, cursors and error
payloads are not passed through.

## Limits and verification

The operation shares SORA's worker and shutdown controls. It has a five-second
total deadline, at most three HTTPS POSTs, and at most 32 KiB of response data
per RPC. Discovery processes up to 32 entries from one page. Reads require
exactly one matching URI, with at most 8 KiB of plain text, Markdown, or JSON
represented as text. Binary and HTML are unsupported. Returned text is never
executed, rendered by the app as HTML, persisted, or used as model input.
Redaction is best effort; treat content as untrusted. Audits record action,
outcome and request ID, not endpoints, URIs, remote IDs or response text.

## Operation feedback and cancellation

Tools → Connectors reports operator configuration. A configured destination
may still be offline, outside this workspace, incompatible or missing
resource support. The last result applies to one operation in this tab.
Open Workspaces to see the destination and check a specific approved URI.
Changing the URI clears the previous preview, status and approval.

Cancel stops waiting locally. A request already sent can still finish at
the peer. On Linux the service interrupts the tracked outbound socket when
it detects a client disconnect. The five-second service deadline remains
in force even if a proxy masks the disconnect. The browser also bounds its
wait at seven seconds. No automatic retry follows cancellation or failure.

A successful read verifies the selected identifier and response format.
The browser rejects a mismatched URI, binary content, oversized text or
a missing untrusted marker. Source statements still need independent
verification. A tools-only server cannot supply documents to this client.

## Repeating the interoperability check

Use an isolated QA environment with the official Python MCP SDK 1.26.0,
its dependencies and /usr/bin/openssl. Run `python -I web/qa/mcp_peer.py`
from the repository root. This optional check is outside the release bundle.
No SDK dependency is added to SORA. It starts a stateless FastMCP peer on
loopback with a temporary certificate, verifies the requested pin and
substitutes only the TCP destination in the QA process. Hostname and
certificate validation remain active. It exercises both JSON and SSE,
filters an unapproved resource, and compares the returned Markdown to
`docs/NEXUS.md`. It never uses the installed owner service.

In the independent Chrome check against that SDK, an isolated owner
workspace used approved fixture URNs and the same loopback mapping. The
browser retrieved JSON, literal Markdown and a copy of the NEXUS guide
from 529c23c. The rendered guide matched the source SHA-256
`53ef1c68cadc7a7182b43d7c7254582676c6121c77a73552cd856760d3e773a5`.
Invalid approval, extra parameters and an unlisted URI were denied. A
slow resource exercised cancellation, timeout and recovery. The installed
SDK 1.12.0 negotiated 2025-06-18 and was rejected as intended.

The scripted browser regression in `web/qa/capabilities.mjs` covers malformed
responses and transient UI states separately. Neither check certifies a
public deployment. A real operator-approved destination, hostname, pin,
workspace and resource list are still needed for that acceptance.

## Existing alternatives

- For an approved local file, use [scoped inspection](SORA_SKILL_EXECUTION.md).
  Python inspection parses the AST and returns bounded counters without
  executing the file. The journal and exact grant remain prerequisites.
- For project or GitHub documentation, import an approved README snapshot
  into Knowledge Base or read an allowlisted document from a compatible
  resource server. For a public repository, see [approved GitHub reads](SORA_PUBLIC_INTELLIGENCE.md#github-read-permissions).
- Use the existing document importer and local search for private technical
  text. PDF extraction requires pdftotext and prlimit. For offline reports,
  use Workspaces with an approved sanitized export. No scan is started.

## Compatibility note for HexStrike AI

The reviewed repository was `0x4m4/hexstrike-ai`, revision
`d689933ff579d839c676c82b231f8e98326c5f04`. Its README identifies HexStrike AI
MCP Agents v6.0 and the repository carries the MIT license. Its requirements
include Flask, Requests and FastMCP below 1.0. None are SORA runtime dependencies. The documented
tool interface does not establish a compatible stateless, read-only resource
endpoint. SORA does not invoke those tools. No code from this repository was
run, bundled or enabled. For offline review, use an approved, sanitized report
in a supported Workspaces format and retain its source and review status.
