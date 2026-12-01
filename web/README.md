# MY_AGENT conversation dashboard

From the release root, run `python3 -m app.conversation.server` or `python3 web/serve.py`. Open http://127.0.0.1:8001. Press Ctrl+C to stop. The shipped assets require no Node installation. The browser calls the local versioned API. The server owns persistence, provider credentials, context selection and inference.

Configure the provider before sending your first message. See [the Linux setup, API and acceptance guide](../docs/PHASE10B.md). A blank configuration allows the dashboard to open and browse history. Every real submission sends recent completed history to the configured inference endpoint. The two sidebar findings are synthetic examples. File selection only displays a local filename.

Enter submits and Shift+Enter inserts a line break. Cancel preserves the partial reply. Reload or reopen a conversation after losing the connection. An in-flight generation continues until completion, explicit cancellation, timeout or server shutdown.

## Frontend development

From this directory run `npm ci --offline --ignore-scripts --no-audit --no-fund`, `npm run build`, and `npm test` using Node 24.22.3. The zero-dependency build performs TypeScript annotation stripping. Semantic tsc checking is separate. The original Phase 10A fixture tests remain available. The live dashboard uses src/live.ts and the local API.
