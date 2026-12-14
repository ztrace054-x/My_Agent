# Python signal delivery

Python signal handlers run in the main thread of the main interpreter. Installation is restricted to that thread. Use a normal thread coordination primitive to notify workers. Keep shutdown logic outside the handler and test that a second shutdown request is harmless.
