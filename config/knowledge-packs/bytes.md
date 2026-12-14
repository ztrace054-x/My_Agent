# Measuring JavaScript payload bytes

Buffer.byteLength with utf8 counts encoded bytes in a string. JavaScript string length measures UTF-16 code units. Apply transport limits to encoded payloads after serialization. Include Bengali and emoji examples in boundary tests to detect incorrect size assumptions.
