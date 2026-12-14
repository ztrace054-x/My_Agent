# Subprocess timeout behavior

If subprocess.run exceeds its timeout, Python kills and waits for the child process before raising TimeoutExpired. Process creation itself may delay a timeout. A deadline for the direct child gives no general guarantee about descendants. Record elapsed time and completion separately.
