# HMAC verification

Use hmac.compare_digest to compare compatible digest values while reducing timing differences linked to their contents. Keep both operands in the same representation. Validate the expected length and encoding first. A successful comparison only covers the data that was authenticated.
