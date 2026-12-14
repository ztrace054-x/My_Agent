# Network address families

For IPv4 and IPv6 resolution use socket.getaddrinfo with AF_UNSPEC. Each candidate describes the address family, socket type, protocol, canonical name and socket address. A resolved address alone says nothing about service readiness.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/socket.html
