# Executor shutdown and pending work

Shutting down an executor with cancel_futures enabled cancels pending tasks that have not started. Running work continues. Even with wait disabled, interpreter exit waits for outstanding tasks. Verify the distinction using one blocked worker and one queued task.
