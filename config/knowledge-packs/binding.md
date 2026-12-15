# SQLite defensive parameter binding

Bind data values using placeholders in sqlite3. Supply a sequence for question marks or a dictionary for named parameters. Keep SQL structure fixed and avoid formatting values into the statement. Test with a surname containing an apostrophe.

Original study note with local verification guidance. Adapted from Python Software Foundation, 3.12, PSF-2.0. Reviewed 2026-12-14.
https://docs.python.org/3.12/library/sqlite3.html
