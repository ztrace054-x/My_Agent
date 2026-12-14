# Linux file descriptor limits

RLIMIT_NOFILE bounds the file descriptors a process may open. Read the current soft and hard limits with getrlimit. Compare the soft limit with peak concurrent sockets and files. A count that continues growing after work drains suggests a lifetime problem worth investigating.
