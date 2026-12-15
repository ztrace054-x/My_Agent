# Temporary directory cleanup

TemporaryDirectory creates an isolated directory and cleans up its contents on context exit. Close open handles and wait for child processes before leaving the block. A background writer can otherwise recreate files during cleanup. Verify removal after exceptional exits too.
