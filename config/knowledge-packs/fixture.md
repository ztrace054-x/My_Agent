# Test fixture cleanup and teardown

Register each acquired resource with addCleanup immediately. unittest unwinds callbacks in reverse order even if setUp fails before the test body runs. Simulate failure after the second acquisition and check both callbacks ran once.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/unittest.html
