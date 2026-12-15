# File metadata during copies

shutil.copy2 attempts to transfer file metadata in addition to file contents. Platform support varies and even a successful copy can omit ownership or access control information. Compare content hashes and verify the exact attributes required for restoration independently.
