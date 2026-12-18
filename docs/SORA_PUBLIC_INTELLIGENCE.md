# Public API intelligence

## Chat workflow

In a signed-in chat, ask a direct English lookup question.

| Lookup | Example |
| --- | --- |
| Current weather | What is the weather at 12.5, -34.1? |
| Currency conversion | Convert 25 USD to EUR |
| Reference rate | Reference exchange rate between EUR and USD |
| npm version and declared license | Latest npm version of @scope/package |
| Declared runtime check | Check npm @scope/package against Node 22.1.0 |
| Publication metadata | Look up DOI 10.9999/example |
| Public GitHub repository | Show GitHub repository ztrace054-x/My_Agent |
| Pinned public file | Read GitHub file ztrace054-x/My_Agent docs/NEXUS.md at f9619ff3228220eb338c2b790c95489d4aa4bc0b |

The browser compares a complete numeric Node.js version locally. Only the
public package is sent to npm after approval. Exact versions, comparisons
with `<`, `<=`, `>`, `>=` or `=`, space-separated constraints and `||` alternatives
with three numeric components are supported. Missing declarations, shorthand,
prereleases and unsupported ranges give an unknown result. A match says
nothing about installation or runtime tests. DOI requests may include
the exact `https://doi.org/` prefix. Only the extracted identifier goes to
Crossref. A pinned README request also accepts “Read GitHub README for
OWNER/REPO at FULL_COMMIT_SHA”. For repository metadata,
“GitHub repository metadata for OWNER/REPO” uses the same approval flow.

Send the request. SORA previews the source, its host, and the exact public
parameters that would leave the service. Choose **Approve lookup** or
**Cancel lookup**. In currency lookups, the amount stays local. When inputs
are missing or unsupported, send the full request again with the requested
values. SORA accepts public coordinates, three-letter currency codes, public
package names, bare DOIs and explicit GitHub values. City geocoding, multi-source requests, and
follow-up parameter inference are outside this grammar. Explicit commands
such as `/research` and Research mode retain their usual behavior. Reasoning
mode does not change the routing of a supported standalone lookup.

Approvals last up to two minutes, are bound to the current owner session, and
admit at most one execution. Reopening the chat or reloading clears its local
lookup bubbles. Lookup text and results stay out of persisted chat history
and model context. An approved result shows the source link and available
timestamps. SORA uses the same source throttle and reads a fresh record on
each admitted lookup. There is no result cache. Opening a source link is a
separate browser action.

## Owner configuration and programmatic use

All six source IDs start disabled. For a future owner-approved run, set
`SORA_PUBLIC_API_SOURCES` in the SORA process environment to a comma-separated
subset of `crossref,npm,open-meteo,frankfurter,github-repo,github` with no spaces. Start the
ordinary server with that environment. Unset the variable or set it to empty
to disable the batch. Unknown IDs fail startup. Enabling `open-meteo` requires
noncommercial use and CC BY 4.0 attribution for displayed data.

Use the existing [owner-authenticated API](SORA_OWNER_AUTH.md).
`GET /api/v1/public-intelligence` lists the fixed hosts, parameter names and
`disabled` or `enabled_unprobed` status without contacting a service.
Send `POST /api/v1/public-intelligence` with the existing owner cookie,
matching `Origin`, `X-MY-Agent: 1`, and `Content-Type: application/json`.
The owner must approve the named destination and the exact public values in
that POST. For example, this synthetic request approves a single DOI lookup.

```json
{
  "source": "crossref",
  "approved_source": "crossref",
  "parameters": {"doi": "10.9999/example"}
}
```

| Source ID | Parameters (all strings) | Returned data |
| --- | --- | --- |
| `github-repo` | `repository` as OWNER/REPO | Public name, default branch, language and archived flag |
| `github` | `repository`, `path`, `commit` | Literal UTF-8 text, size, Git blob ID, exact commit and path |
| `crossref` | `doi`, a bare supported DOI of up to 240 characters | DOI, title, publication year and venue when supplied |
| `npm` | `package`, a public lowercase name or `@scope/name`, up to 214 characters | The version assigned to npm's `latest` tag, declared license and optional Node.js engine range. A range alone cannot prove compatibility. |
| `open-meteo` | `latitude` and `longitude`, decimal degrees in ±90 and ±180 with up to six decimal places | Current model time in UTC, temperature in °C, relative humidity in percent and wind speed in km/h |
| `frankfurter` | `base` and `quote`, distinct uppercase three-letter currencies, and `amount`, a nonnegative decimal up to 999999999999 with up to six decimal places | Rate date, blended reference rate and unrounded local Decimal result as a string |

Use public identifiers and public locations. Each success has `source`,
`source_url`, `retrieved_at` in UTC, `untrusted: true` and the projected
`record`. Include source attribution when presenting results. Retrieval time
records when SORA checked the source. Weather includes the provider's model
timestamp, and rates include the date of the underlying reference rate.
npm's `latest` tag is a publisher choice. Rate dates can lag on holidays or
for currencies that update less often. Consumers should display returned
text as plain data. The API leaves chat, Memory, RAG, and workspace evidence
out of the request and stores no lookup transcript or response. The existing
Research button still uses its KB/Wikipedia flow.

One fixed HTTPS GET per approved request shares the existing worker limit and
shutdown signal. The fetch rejects redirects, private or mixed DNS results,
unexpected media types, compressed content, and JSON bodies over 256 KiB.
The total request deadline is six seconds. Per source, the process admits
one attempt every 15 seconds and honors upstream backoff on applicable
responses. The throttle resets with the process. Limits also apply to failed
attempts. A local cooldown and upstream throttling have distinct 429 codes.
Upstream absence returns 404, unsupported parameters rejected upstream
return 422, transport/protocol errors return 502, upstream unavailability
returns 503, and expiry returns 504.
SORA makes no automatic retry or alternate-source request.

## GitHub read permissions

Enable each operation independently. Review the host, public repository
name and any file path and commit before approving. Use a full lowercase
40-digit Git commit ID. Use simple ASCII path segments without spaces,
dot prefixes, query strings or URL escapes. Files are limited to 32 KiB.
An explicit README request with a commit selects README.md.

Both operations share a cooldown for api.github.com. Neither uses a GitHub
account, an access token, a private checkout or a provider. If the public
API rate-limits a request, wait for its backoff to expire. Do not infer
that the repository is missing. Stop abandons a pending browser result.
The server may already have sent the approved GET.

The file reader checks GitHub's pinned link, path, size, Base64 content,
UTF-8 and Git blob ID before display. These checks establish consistency
with the returned record. They do not authenticate a commit signature or
establish that code is safe. Text stays outside model history, indexing
and execution. Import a separate approved snapshot for private KB search.

## Integration matrix

Endpoint and plan information was checked against documentation. Runtime
responses for the new batch and model adapters were exercised with offline
fixtures. The [public-apis catalog](https://github.com/public-apis/public-apis)
served as an index.

| Capability | Status | Endpoint, access and decision |
| --- | --- | --- |
| Gemini | Existing, credential-dependent | Fixed Google OpenAI-compatible Chat Completions. Set `GEMINI_API_KEY` privately, select Gemini explicitly, and verify the exact model and project are eligible for no-cost usage. `MY_AGENT_MODEL` defaults to `gemini-2.5-flash`. Billing and quota are project-side. [Setup](GEMINI.md) · [Pricing](https://aistudio.google.com/docs/pricing) · [Limits](https://aistudio.google.com/docs/rate-limits) |
| GroqCloud | Existing, credential-dependent | Fixed Groq OpenAI-compatible endpoint and `openai/gpt-oss-120b`. Set `GROQ_API_KEY` privately and `MY_AGENT_GROQ_FREE_CONFIRMED=yes` after confirming the Free plan. Select GroqCloud explicitly. Existing quota estimates and stop marker apply. [Limits](https://console.groq.com/docs/rate-limits) |
| OpenAI | Optional text provider | [Owner-approved paid or legacy no-cost configuration](SORA_PAID_PROVIDER_ACTIVATION.md#openai). |
| Anthropic | Optional native text provider | [Owner-approved server-only key, exact model and request limits](SORA_PAID_PROVIDER_ACTIVATION.md#anthropic). |
| OpenRouter | Deferred, credential-dependent | Free variants currently have a published 20/min and 50/day allowance without at least $10 in historical purchases. A candidate must pin an exact approved `:free` model and upstream, verify all relevant current price fields are zero, apply explicit zero-price caps, disable provider and model fallback, and fail closed on unknown pricing or an unavailable route. The dynamic free-model router would conflict with explicit model selection. No supported SORA configuration in this batch. [Limits](https://openrouter.ai/docs/api_reference/limits) · [Model metadata](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties) · [Routing](https://openrouter.ai/docs/guides/routing/provider-selection) |
| English Wikipedia | Existing, optional, keyless | Configured public search with bounded extracts in `/research`. Existing planning, consent and citation validation apply. [Research configuration](SORA_DEEP_RESEARCH.md) |
| Crossref | Implemented, keyless | `api.crossref.org/works/{doi}`, public DOI pool at 5 requests per second with concurrency 1. Bibliographic metadata is generally reusable. Abstracts can have separate rights and are excluded from the result. [Endpoint](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) · [Access](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication) |
| npm Registry | Implemented, keyless | `registry.npmjs.org/{package}/latest` reads public version metadata. The registry terms apply. The package's declared license is informational. The docs reviewed publish no fixed anonymous quota for this route. [Endpoint](https://github.com/npm/registry/blob/main/docs/REGISTRY-API.md) · [Terms](https://docs.npmjs.com/policies/terms/) |
| Open-Meteo | Implemented, keyless | `api.open-meteo.com/v1/forecast` with current variables only. Noncommercial hosted access, CC BY 4.0, published ceilings of 600/min, 5,000/hour, 10,000/day and 300,000/month. [Endpoint](https://open-meteo.com/en/docs) · [Terms](https://open-meteo.com/en/terms) |
| Frankfurter | Implemented, keyless | `api.frankfurter.dev/v2/rate/{base}/{quote}`. Public API is abuse-rate-limited without daily or monthly quotas. Code is MIT and underlying data terms vary by provider. [Endpoint and limits](https://frankfurter.dev/) · [Data terms](https://frankfurter.dev/license/) |
| arXiv | Deferred, keyless | `export.arxiv.org/api/query` returns Atom. Legacy API requires a single connection and at least three seconds between requests. Descriptive metadata is CC0, with separate article rights. Defer the additional parser and preprint source policy. [Endpoint](https://info.arxiv.org/help/api/user-manual.html) · [Terms](https://info.arxiv.org/help/api/tou.html) |
| GitHub repository metadata and [file contents](https://docs.github.com/en/rest/repos/contents) | Implemented, opt-in and public only | `api.github.com/repos/{owner}/{repo}` allows anonymous reads with a 60/hour originating-IP limit plus secondary limits. Repo terms and licenses govern content. These calls share GitHub’s anonymous budget with other requests from the same IP. [Endpoint](https://docs.github.com/en/rest/repos/repos#get-a-repository) · [Limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api) · [Terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) |
| REST Countries | Deferred, credential-dependent | Documented hosted Countries API v5 uses a bearer key. The free plan is for evaluation and personal use. Hosted data and reuse follow service terms. [Endpoint](https://restcountries.com/docs/countries) · [Terms](https://restcountries.com/docs#acceptable-use) · [Plans](https://restcountries.com/plans) |
| Open Library | Deferred, keyless | `openlibrary.org/search.json`, 1 request/s anonymous and 3/s with identification. Catalog contributions use CC0. Book text and cover rights are separate. Book-specific discovery ranks below DOI and package metadata for this batch. [Endpoint](https://openlibrary.org/dev/docs/api/search) · [Limits](https://openlibrary.org/developers/api) · [Catalog rights](https://openlibrary.org/help/faq/using) |

## Defensive sources review

The existing [vulnerability intelligence](SORA_VULNERABILITY_INTELLIGENCE.md)
path retains NVD, MITRE CWE, CISA KEV, GitHub Advisory and OSV. These sources
support existing public identifier lookups and local evidence applicability.
The general lookup API accepts no security artifacts or target indicators.

| Security data source | Decision |
| --- | --- |
| VirusTotal | Deferred. Existing-report retrieval requires an API key and discloses the queried indicator. The public allowance is 4/min and 500/day and excludes commercial products and certain business workflows. [API terms](https://docs.virustotal.com/reference/public-vs-premium-api) · [Existing-report endpoint](https://docs.virustotal.com/reference/file-info) |
| AbuseIPDB | Deferred. `CHECK` discloses an IP to the service. The standard key allowance is 1,000 checks/day. Reputation is third-party reporting. [API and limits](https://docs.abuseipdb.com/) · [Terms](https://www.abuseipdb.com/legal.html) |
| URLhaus | Deferred. Community feed access requires an Auth-Key and fair use. The feed URLs can contain that key, requiring a dedicated secret-safe transport review before any integration. Some commercial uses require a subscription. [Community API](https://urlhaus.abuse.ch/api/) |

No credentials are required for the implemented lookups. Any live probe or
new credential setup remains a separate owner decision.
