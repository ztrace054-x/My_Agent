# URL parsing and validation

urlsplit separates URL components but does not establish that a destination is valid or approved. Validate scheme, hostname, port and path against the application policy before use. Treat every redirect as another decision. Test with local strings and no outgoing requests.
