# Phase 10A web interface engineering report

Mission MYA-P10A-UI-001 · **IMPLEMENTED BUT NOT FULLY VERIFIED**

The packaged dashboard starts with Python alone. Open the extracted directory, run `python3 web/serve.py`, then open http://127.0.0.1:8000. Stop with Ctrl+C. No configuration or installation is needed for ordinary use.

## Source and provenance

The input was MY_AGENT_Phase09B_S001-01_Fixed.zip. Its computed SHA-256 matched both the supplied sidecar and the owner’s expected c4862bdd113076f6ef522661881a8929b930e3485df55d679ed9d6d09e1c39ac. ZIP CRC passed, all 177 file digests in PHASE09B_MANIFEST.json matched and all 178 lines in PHASE09B_SHA256SUMS.txt verified. All 107 tracked parent files matched the distribution byte for byte.

Branch `phase10a-web-ui` ends at `675f90fe226260565008a23aa30a13f521c84508`, tree `2a64307d44ffa4db395bf45b607cbf77a6a179f3`. Its parent is `ec906a91ec1cac33171bb576daecab1789cdb354`, tree `83e5d1b009e5b5607542a2397a829b15864d9fd5`, from the corrected archive’s bundle. An earlier local import starts this history. Authenticated upstream ancestry before that import remains unverified. Recover the branch with `git clone -b phase10a-web-ui evidence/phase10a.bundle phase10a-checkout`. Only web/ changed in the commit. No merge or deployment took place.

## Architecture and delivery

The parent contains the Python application and advisory modules under app/, configuration, tests and a CPython 3.12 Linux lock for the existing LangGraph stack. The prototype uses no Python application imports. Its server only serves four allowlisted static assets on IPv4 loopback. It exposes no action, messaging or upload endpoint. The corrected source archive remains separate. This ZIP ships the tracked Git source and all frontend runtime assets. Distribution-only Python wheels in the original archive are unnecessary for the UI and remain in the original release.

Node 24.22.3, npm 11.19.1 and Python 3.12.14 were available. React, Vite and the TypeScript compiler were unavailable offline. The compatible fallback uses TypeScript, native modules, responsive CSS and Node's built-in type stripper. The dependency manifest and npm lock pin the tested Node version and require zero npm packages. The checked-in dist assets are the production build.

The UI instantiates an AdvisoryService implemented by MockService. Conversation messages, filenames, timestamps and history stay in tab memory. The fixture generates fixed text chunks. Files are never read or executed. Provider inference, indexing and retrieval remain disconnected. The settings views describe these limits. Enter-to-send is a working session preference. Data privacy follows from the static server, in-memory state, escaped text and connect-src 'none'. No security authority, approval, reviewer identity, audit or recovery path is invoked.

## Verification

| Check | Outcome and evidence |
|---|---|
| Offline setup and production build | Passed. From web/, npm ci --offline --ignore-scripts --no-audit --no-fund and npm run build both exited successfully. See evidence/build.log. |
| TypeScript | Both modules transpiled and executed. Semantic tsc checking was unavailable. |
| Mock service | npm test ran 2 tests, 2 passed, 0 failed, 0 skipped. Assertions cover history isolation, metadata, invalid inputs, deterministic chunks and completed replies. |
| Browser startup and navigation | Passed in QtWebEngine 5.15.2, Chromium 83. The browser loaded the served dashboard, visited every main section and all six settings views, opened a finding and toggled the composer preference. |
| Conversation and attachment | Passed. A synthetic text file was selected via the browser file input. Filename feedback appeared. Shift+Enter did not submit. Enter started a streamed demo response. The assistant message rendered fenced JSON. A second conversation opened and the first was retrieved through history. The check of Shift+Enter used a synthetic key event and did not verify native text insertion. |
| Empty and error states | Passed. Blank send was disabled, an empty knowledge base rendered, and a forced over-limit message produced an error. A subsequent valid submission completed. |
| Layout and controls | Captured desktop at 1366×860 and mobile at 390×844. Tablet at 768×1024 and mobile passed horizontal overflow checks. Mobile menu navigation worked. Primary composer controls had accessible labels. No screen-reader or comprehensive accessibility certification was performed. |
| Network boundary | The monitored final browser scenario requested the page, CSS and two JS modules, all on 127.0.0.1:8000. No provider calls occurred. See evidence/browser.log and evidence/http.log. |
| Chrome and Firefox | Standalone Chrome and Firefox were unavailable. Embedded Chromium coverage does not establish acceptance in either requested desktop browser. |
| Parent application | A source comparison verified the 107 original tracked files. The Python regression suite was not rerun for this isolated frontend. |

Browser assertions are in web/qa/browser.mjs. To repeat with a local Chromium debugging session on port 9222 and the dashboard running on port 8000, run `node browser.mjs` from web/qa. Use a disposable local browser profile. The runner writes screenshots in its working directory. The delivered captures are evidence/desktop.png, conversation.png and mobile.png. Browser tests use the debugging protocol for file selection and keyboard events. Ordinary dashboard operation uses no debugging port.

## Remaining acceptance

Run the shipped dashboard in current desktop Chrome and Firefox. Exercise native file selection, Enter and Shift+Enter, keyboard focus and viewport resizing in both. Run strict semantic TypeScript checking when a pinned offline compiler becomes available. Conversation history resets on refresh. The prototype supports a small Markdown subset and synthetic findings. Real providers, RAG and multi-user operation are outside this release.
