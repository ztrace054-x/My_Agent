# AI agent handoff boundaries

A handoff transfers conversation control to a specialist. In the OpenAI Agents SDK, input_filter can restrict the history forwarded to the receiving agent. Selecting a destination alone does not minimize history. Check the forwarded context using a synthetic marker.

Original study note with local verification guidance. Adapted from OpenAI, 2026-12-14 snapshot, MIT. Reviewed 2026-12-14.
https://openai.github.io/openai-agents-python/handoffs/
