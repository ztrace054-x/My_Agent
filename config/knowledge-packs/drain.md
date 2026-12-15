# Node writable stream backpressure

A false return from write means the producer should pause until the writable stream signals drain. It does not mean the current chunk should be sent again. Use a slow consumer test to check bounded buffering, ordering and the absence of duplicate chunks.
