# Monotonic elapsed time

Use time.monotonic for elapsed intervals and deadlines. Its reference point is unspecified and wall clock updates do not move it backwards. Compute the remaining budget from one deadline so several steps cannot each consume the full original allowance.
