# Debugging stalled Python workers

Schedule a traceback using faulthandler.dump_traceback_later before a suspected hang. Keep the output file open until the dump completes or cancel_dump_traceback_later cancels it. Cancel pending diagnostics after a successful run.

Original study note with local verification guidance. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/faulthandler.html
