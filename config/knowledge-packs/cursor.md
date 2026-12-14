# MCP pagination

An MCP client can fetch the next page when a response includes nextCursor. Pass this opaque cursor to the next request without interpreting it. A missing nextCursor indicates completion. Bound the number of pages and stop if the server repeatedly supplies the same cursor.
