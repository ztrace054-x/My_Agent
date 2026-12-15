# Structured asyncio concurrency

A TaskGroup waits for its children on exit. If a child raises an ordinary exception, remaining siblings are cancelled before failures are collected in an exception group. Put cleanup in finally and propagate cancellation. Test that a slow sibling releases its handle after another child fails.
