# HTTP connection reuse

With HTTPConnection, finish reading the response body before sending a new request over the same connection. For an oversized response, closing the connection avoids buffering an unlimited body just to reuse it. Test two sequential responses and interruption of the first.
