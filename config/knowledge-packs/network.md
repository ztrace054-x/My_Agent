# IP network boundaries

ip_network with strict mode rejects a network definition with host bits set. With strict=False it masks those bits to produce a network address. Require a deliberate choice before normalizing user input. Test a single address separately from an entire prefix.
