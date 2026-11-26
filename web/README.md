# MY_AGENT local dashboard

From this directory, run `python3 serve.py` and open http://127.0.0.1:8000 in a browser. Press Ctrl+C in the same terminal to stop. The included dist folder is ready to serve. Python 3 uses its standard library. No installation, login or internet connection is needed.

Choose a starter prompt, select an optional attachment, and press Enter or click Send. Shift+Enter inserts a newline. Recent conversations remain available until this tab reloads. On a narrow screen use the menu button to open navigation and scroll below the conversation for workspace context.

## Development

Node 24.22.3 and npm 11.19.1 were used. The manifest and lockfile contain zero third-party dependencies. Run the following in this directory.

```sh
npm ci --offline --ignore-scripts --no-audit --no-fund
npm run build
npm test
```

The build strips TypeScript annotations and copies the HTML and CSS. It does not perform semantic type checking. The browser uses standard DOM APIs and native JavaScript modules. The dashboard constructs one AdvisoryService in src/app.ts. Its contract and local demonstration implementation live in src/mock.ts. A future adapter can implement the contract. The demo has no HTTP endpoints for messages, attachments, or approvals.

The composer displays file names only. All example responses and records are synthetic. Reloading the page clears history and settings. Markdown supports headings, bold text, example lists and fenced code. HTML is escaped. The local HTTP server allowlists four static assets and sends a restrictive Content Security Policy.
