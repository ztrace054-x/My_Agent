# Distinguishing SQLite contention from corruption

SQLITE_BUSY commonly involves another database connection. SQLITE_LOCKED can indicate a conflict within one connection or a shared cache. SQLITE_CORRUPT describes a different failure. Record the result code and the operation before deciding whether a retry is permissible. An integrity failure warrants investigation.

Source — SQLite project, Result and Error Codes, accessed 2026-12-15. https://www.sqlite.org/rescode.html
