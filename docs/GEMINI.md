# Gemini provider

The running Groq release always constructed GroqFree, ignoring GEMINI_API_KEY.
Select explicitly with MY_AGENT_PROVIDER=Gemini. Set GEMINI_API_KEY privately in
that server process. MY_AGENT_MODEL defaults to gemini-2.5-flash and may select
another Gemini text model available to your account. Restart the server after
changing its environment. Credentials are not accepted by the browser or stored
in SQLite. Google endpoint: https://generativelanguage.googleapis.com/v1beta/openai.
Reference: https://ai.google.dev/gemini-api/docs/openai

Start from the project root: python3 -m app.conversation.server
Dashboard: http://127.0.0.1:8001
For an authorized synthetic inference check: python3 scripts/check_live_conversation.py --live

Gemini is the default when `MY_AGENT_PROVIDER` is unset. To use Groq, set `MY_AGENT_PROVIDER=GroqCloud`.
Existing GROQ_API_KEY, free-plan confirmation and quota-stop
safeguards remain intact. There is no automatic provider fallback or retry.
Both providers require approval to send each message and bounded recent history.
SQLite path and schema are unchanged; provider errors remain sanitized.
Changing providers can send existing history to the selected provider after
approval. Use a fresh conversation for verification.

For subsequent Gemini starts, use scripts/start_gemini.sh with GEMINI_API_KEY
already exported in that terminal. The launcher does not save the key to disk.
