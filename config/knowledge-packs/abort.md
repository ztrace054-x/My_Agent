# JavaScript cancellation deadlines

AbortSignal.timeout creates a signal that aborts after a delay in milliseconds. An operation must observe the supplied signal to stop. Separate the UI decision to stop waiting from confirmation that the underlying operation ended. Test a late result after cancellation.
