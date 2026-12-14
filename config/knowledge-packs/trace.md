# Python allocation growth

Start tracemalloc before the workload. Compare snapshots with compare_to grouped by line number to see allocation changes. Repeat the same workload after warmup to distinguish initialization from persistent growth. Traced Python allocations do not measure total process memory.
