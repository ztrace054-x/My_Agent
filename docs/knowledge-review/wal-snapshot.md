# Backing up a live SQLite database

Committed rows may still reside in the write-ahead log. Copying the main file alone can lose those rows. Use the SQLite backup interface and test the resulting snapshot on a separate connection. Include a known committed row that has yet to be checkpointed.

Source — SQLite project, Online Backup API and WAL section 4, accessed 2026-12-15. https://www.sqlite.org/wal.html
