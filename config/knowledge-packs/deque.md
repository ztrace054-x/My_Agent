# Bounded history buffers

A deque with maxlen discards items from the opposite end when an append would exceed capacity. Appending on the right of a full buffer drops the oldest leftmost item. Use it for recent diagnostic samples only when that loss is intentional.
