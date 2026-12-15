# File digest verification

Open a readable file in binary mode for hashlib.file_digest. The helper may leave the file object in an unspecified state. Close it after hashing. Compare against an independently approved digest and check that a one-byte edit fails verification.
