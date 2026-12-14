# Bounded application memory

An lru_cache retains references to arguments and results until eviction or invalidation. Choose a finite maxsize for a growing key space. Use cache_clear() when the source changes and inspect cache_info() to compare hits and misses.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/functools.html
