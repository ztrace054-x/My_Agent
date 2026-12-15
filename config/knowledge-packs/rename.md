# Linux atomic file replacement

On Linux, stage a complete file on the destination filesystem. A successful os.replace switches the directory entry atomically. Moving across filesystems can fail. Atomic visibility alone does not demonstrate crash durability.

Original study note with local checks. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/os.html
