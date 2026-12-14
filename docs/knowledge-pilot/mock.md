# Isolating a dependency in tests

Patch the name where the consumer looks it up. A module that imports a function directly keeps its own binding. Changing the original module later can leave the caller untouched. Check the replacement received the expected call.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/unittest.mock.html
