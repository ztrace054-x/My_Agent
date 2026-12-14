# JavaScript event ordering

Node.js EventEmitter invokes listeners synchronously in registration order. A slow handler delays later handlers. Distinguish the order callbacks start from the order asynchronous work completes when debugging JavaScript event timing.

Original study note with local checks. Adapted from Node.js contributors, 22.x, MIT. Reviewed 2026-12-14.
https://nodejs.org/docs/latest-v22.x/api/events.html
