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

Offline contracts exercise the request sequence, JSON/SSE framing,
workspace and destination binding, redaction, limits and denial paths. They
do not establish TLS reachability or interoperability with a particular server.
No live MCP server was contacted.
