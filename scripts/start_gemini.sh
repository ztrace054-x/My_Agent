#!/bin/sh
# Read an existing exported key; never print it or put it in command arguments.
set -eu
if [ -z "${GEMINI_API_KEY:-}" ]; then
  printf '%s\n' 'Set GEMINI_API_KEY privately in this terminal before starting.' >&2
  exit 1
fi
export MY_AGENT_PROVIDER=Gemini
export MY_AGENT_MODEL="${MY_AGENT_MODEL:-gemini-2.5-flash}"
cd "$(dirname "$0")/.."
exec python3 -m app.conversation.server
