# Duplicate log messages

A logger with propagate enabled passes records to ancestor handlers. Attaching handlers to both the child and the root can print one event twice. Use one handler at the shared ancestor or deliberately stop propagation for a separate output.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/logging.html
