# SQLite transaction boundaries

With Python 3.12 sqlite3 autocommit set to False, the driver keeps a transaction open and starts another after commit or rollback. Explicitly commit a completed unit of work. Reopen the database using a separate connection to verify durable rows and rollback behavior.
