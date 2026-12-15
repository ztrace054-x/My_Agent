# Python SQLite connection ownership

Python sqlite3 normally checks which thread opened a connection. Turning off check_same_thread removes that check. Decide who owns transactions and how to serialize writes before sharing a connection. Exercise concurrent writes against a temporary database and verify the committed records independently.

Source — Python Software Foundation, Python 3.12 sqlite3.connect. https://docs.python.org/3.12/library/sqlite3.html
