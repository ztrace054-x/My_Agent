# SORA owner authentication

The conversation HTTP service is single-owner. Public GET routes serve the login shell, its static files and a minimal health response. POST `/api/v1/auth/login` is the only public authentication operation. Session status and logout require the current session. Every other API request passes a server-side session check before accessing the conversation store, event stream or model provider. Memory and knowledge management remain owner-only local commands. The Unix review service keeps its independent peer-identity boundary.

## Initialize and run locally

From the checkout, using the locked Python 3.12 environment and the same `MY_AGENT_DB` configured for the service:

```sh
python -m app.conversation.auth init
python -m app.conversation.server
```

Use a dedicated OS account and a unique password of at least 15 characters. Initialization prompts without echo, requires a terminal and refuses to overwrite an existing owner. The auth SQLite file is in a private `.sora-auth` directory beside the conversation database. It stores a salted scrypt verifier, a failure budget and a hash of the current session token. The conversation schema is unchanged. The program entry point requires a private owner directory and refuses to open existing conversation or lock files with unsafe modes or ownership. Close the service and back up the SQLite data using a verified private snapshot before upgrading an existing installation.

Local mode listens on loopback and uses a host-only HttpOnly SameSite=Strict cookie. It is intended for a trusted workstation. Local HTTP cookies are not scoped to TCP ports. Use a dedicated HTTPS hostname and the socket mode below for proxy deployments. The browser does not store credentials in localStorage.

A successful login replaces the previous session. Sessions expire after eight hours, logout removes the server record, and `python -m app.conversation.auth revoke` clears sessions from the local terminal. Five failed attempts within one minute temporarily throttle login globally. If an attacker can reach login they can temporarily deny sign-in, so restrict ingress as appropriate. Restoring an auth database can restore an unexpired session. Revoke sessions before allowing access to a restored service.

## Private HTTPS proxy mode

Set `SORA_HTTPS_ORIGIN` to a canonical HTTPS origin such as `https://sora.example.test` without a path or trailing slash. This replaces the TCP listener with the owner-private `.sora-auth/proxy.sock` Unix socket. Run the explicitly trusted TLS proxy under the same dedicated service UID. Configure HTTPS-only ingress for that exact hostname, preserve the validated Host and browser Origin, disable buffering for event streams, and do not log Cookie or request bodies. Use a private network or explicit access restrictions. SORA does not consume forwarded headers. HTTPS mode uses a host-only `__Host-` cookie with Secure, HttpOnly and SameSite=Strict. POSTs require the exact configured Origin, JSON and the application request header. Configure host-level isolation and TLS separately before staging.

After an unclean exit, managed startup can reclaim an owner-owned socket only if the proxy lock is available and a local connect is refused. Startup refuses a live listener or an unexpected file at the socket path. See [SORA operations](SORA_OPERATIONS.md). If auth state is corrupt or has invalid permissions, restore a private verified backup and revoke sessions before connecting the proxy. Do not discard the conversation database to recover authentication.
