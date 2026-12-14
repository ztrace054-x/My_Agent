# MCP request cancellation

An MCP cancellation notification carries the original requestId. It can race with a completed response. Keep a record of outstanding requests so a late result cannot update another operation. A client must not cancel initialization.
