# Dynamic resource ownership

ExitStack registers cleanup as resources are acquired and unwinds callbacks in reverse order. This works with a variable number of resources. When acquisition fails midway, earlier registrations still run as the stack exits. Test failure before the final acquisition.
