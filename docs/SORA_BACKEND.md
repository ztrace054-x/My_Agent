# SORA backend milestone

The engineering checkout is the existing work/MY_AGENT repository on feature/sora-core-skills, based on the frozen UI at eb5b9e4. The checkout archive and consistent SQLite snapshots are under work/backend-backup in this workspace. The original Gemini service runs from /home/saad/Downloads/MY_AGENT_Groq_Free on 8001. Port 8002 runs the disposable Phase 1 demo. Neither service was replaced.

## Requests and identity

The conversation API records a turn in SQLite, the engine builds recent history, and the adapter sends a system message followed by optional reviewed reference material and conversation messages. The service streams stored response deltas to the browser. Credentials remain server-side. Gemini uses the existing Google OpenAI-compatible chat endpoint with bearer authentication and gemini-2.5-flash. To start the feature checkout for a future rollout, use the existing scripts/start_gemini.sh with GEMINI_API_KEY privately exported and the production port available. Do not run a second writer against the same database.

config/sora-core.md defines SORA's identity, Saad as owner, language matching, evidence discipline and instruction hierarchy. Persistent chat history is separate from the prompt. Model compliance is probabilistic.

## Skills and permissions

config/skills/catalog.json records descriptions, triggers, dependencies, compatibility, authorship, license and version. The loader validates metadata and cycles and reads only the activated text and its dependencies. Longest matching trigger wins, with a deterministic name tie-break. References have lower precedence than the system message. The installed evidence-report skill is independently authored for analysis of supplied material and remediation. The file format follows the metadata-plus-Markdown convention described at https://agentskills.io/specification. Imported executable packages are unsupported. The loader logs selected names and versions. No executable tools are registered on the conversation path.

The existing backend provides exact asset allowlists/exclusions and a separate owner-review system. Chat skill selection cannot authorize execution. No external scan was performed. Enforcement of written scope, rules of engagement, per-target rate limits and owner confirmation for future active tools has not been demonstrated as an end-to-end workflow. Autonomous offensive workflows and exploit development were excluded.

## Verification and remaining work

The original Gemini server returned SORA_LIVE_OK. The feature checkout sent the same exact acceptance request on a temporary database, recalled it in a second turn and retained all four messages after restart. Each response arrived as one SSE event. Live calls used synthetic conversation text. Cancellation and multi-event delivery were exercised with fixtures. Billing tier was not independently verified.

Final tests: 298 backend tests and 9 subtests passed. The frontend test command passed, and Chrome regression checks passed on four widths against the final backend. The web directory has no diff from eb5b9e4. No UI rebuild, deployment or push was performed.

The repository inventory records 16 projects. It is a triage record, not comprehensive dependency, license, or malicious-content clearance. One reporting candidate explicitly requests working credentials in report examples; it was rejected in favor of the local redacting template. For further work, complete individual defensive skill and per-file license reviews, then evaluate identity, bilingual responses and injection handling behaviorally with a small consented model-evaluation set. Current prompt tests verify assembly and instruction content, not guaranteed model behavior. Rollout to the owner service remains a separate decision.
