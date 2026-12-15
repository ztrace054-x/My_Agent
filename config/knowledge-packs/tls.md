# TLS service identity

For an HTTPS client, ssl.create_default_context() enables certificate verification and hostname checking. Pass the expected service name as server_hostname when wrapping a socket. If verification fails, check the trust store and service name before retrying.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/ssl.html
