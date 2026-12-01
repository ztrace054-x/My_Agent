# From the repository root, activate the app's Python environment.
# Use the server's Gemini environment configuration.
# Run: python -m scripts.gemini_smoke

from time import monotonic

from app.conversation.providers import Config, Control, Gemini, ProviderFailure


PROMPTS = (
    ("question", "What is the capital of Japan?"),
    ("citation", "Source [1]: The library closes at 6 p.m. When does it close? Cite [1]."),
    ("list", "List three common fruits."),
    ("bangla", "বাংলাদেশের রাজধানীর নাম কী? বাংলায় উত্তর দিন।"),
    ("blank", "   "),
)
STOP_ERRORS = {"provider_quota", "provider_auth"}
PROVIDER_ERRORS = STOP_ERRORS | {
    "provider_http_error", "provider_timeout", "provider_dns_capacity",
    "invalid_stream", "incomplete_response", "incomplete_stream", "output_limit",
}


class SmokeGemini(Gemini):
    def observe_headers(self, response):
        # The shared transport otherwise groups HTTP 429 with other HTTP errors.
        if response.status == 429:
            raise ProviderFailure("provider_quota")


def main():
    started = monotonic()
    passed = attempted = 0
    stopped = None
    try:
        provider = SmokeGemini(Config.load().timeout)
    except ValueError:
        stopped = "invalid_provider_configuration"
    else:
        if not provider.configured:
            stopped = "provider_not_configured"

    if stopped is None:
        for label, prompt in PROMPTS:
            attempted += 1
            began = monotonic()
            length = 0
            has_text = False
            error = None
            try:
                for chunk in provider.stream([{"role": "user", "text": prompt}], Control(provider.timeout)):
                    length += len(chunk)
                    has_text = has_text or bool(chunk.strip())
            except ProviderFailure as exc:
                code = str(exc)
                error = code if code in PROVIDER_ERRORS else "provider_error"
            except Exception as exc:
                error = type(exc).__name__
            else:
                if not has_text:
                    error = "empty_response"

            passed += error is None
            elapsed = (monotonic() - began) * 1000
            result = "FAIL" if error else "PASS"
            detail = f" error={error}" if error else ""
            print(f"{label}: {result} latency_ms={elapsed:.0f} response_chars={length}{detail}", flush=True)
            if error in STOP_ERRORS:
                stopped = error
                break

    suffix = f" stopped early: {stopped}" if stopped else ""
    total = (monotonic() - started) * 1000
    print(f"Summary: {passed} passed, {attempted - passed} failed, "
          f"{len(PROMPTS) - attempted} skipped; total_ms={total:.0f}{suffix}")
    return 0 if passed == len(PROMPTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
