# Security architecture

The socket service handles local defensive evidence. A connection's Linux `SO_PEERCRED` UID is the authentication principal. Filesystem permissions on the socket directory and endpoint limit who can connect. Submitters create requests, while only the assigned allowlisted reviewer can preview, decide or retrieve a draft. Startup and per-request checks reject overlapping roles and the service UID. A decision binds the request's scope policy, evidence digest and attribution. A completed decision cannot be repeated.

Run the service under a dedicated non-root UID. Use trusted, non-symlinked directory chains, private state at mode `0700`, a socket parent at `2750` with an explicitly configured group, and a socket at `0660`. The service opens directories component by component and uses directory descriptors to bind and manage the node. It records the socket inode for orderly cleanup. After a crash, the service refuses to replace an existing endpoint.

Only authorized peers enter the bounded request pool. The listener has a backlog of 16, with up to 16 active connections, at most two per UID and 30 admitted connections per UID per 60-second window. A request has a three-second read deadline, a one-second response timeout and a 128 KiB frame cap. Canonicalized redacted evidence is at most 64 KiB. Each submitter can have up to 32 undecided, unexpired reviews, and the service caps retained operation files at 1,024. Stop the service and use a verified deployment rotation procedure when retention reaches capacity. Evidence is not automatically deleted.

SQLite and an advisory checkpoint lock serialize approved ledger updates. Submission events record the kernel-authenticated submitter UID separately from the assigned reviewer UID. Decisions retain their timestamps and outcomes in the ledger. Protected JSON Lines records invocation outcomes, including denial, observed expiry and draft retrieval. The security log retains a current and prior 512 KiB file. It records safe action and outcome codes, operation ID for authenticated successful or expired operations, and the UID where kernel credentials were available. Expiry is recorded when observed on a request. Back up the log outside the service trust domain for longer retention. When logging fails, the service withholds preview and draft responses. Already committed submissions and decisions retain their truthful response.

The Phase 07 offline CLI uses a separate LangGraph workflow and a self-reported reviewer. Its results have no authority in the socket workflow. Redaction masks recognized patterns. Pre-sanitize evidence before submission.


## Conversation retrieval boundary

Phase 18 shares only eligible knowledge or memory records selected by the existing consent and scope checks. The retrieval scorer runs locally and returns no executable instructions. The provider receives excerpts as untrusted user-role data. The backend validates exact quotes and citations before rendering an evidence answer. Document parsers process bounded local input. No URL fetch, OCR, hosted embedding, or tool execution is part of retrieval. See [knowledge ingestion and retrieval](PHASE5_KNOWLEDGE.md).
