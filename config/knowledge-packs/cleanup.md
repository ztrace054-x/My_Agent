# Python resource cleanup

Use contextlib.closing around an object with a close method when the object lacks its own context manager. Leaving the with block calls close() even during exception unwinding. Test by raising an exception in the block and checking the resource afterwards.

Original study note with local verification guidance. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/contextlib.html
