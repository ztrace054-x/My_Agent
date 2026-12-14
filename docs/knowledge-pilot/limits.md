# Resource limits for JSON input

Untrusted JSON can consume substantial CPU and memory during decoding. Bound input bytes before parsing at the trust boundary. Test both the largest allowed document and one byte over the limit. Validate the resulting structure separately.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/json.html
