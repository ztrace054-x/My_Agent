# MCP initialization handshake

The client starts with initialize and proposes a protocol version and capabilities. The server identifies its supported version and capabilities. A client unable to support the selected version should disconnect. Send the initialized notification before normal operations.
