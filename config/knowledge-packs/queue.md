# Bounded asyncio backpressure

A positive maxsize limits items waiting in an asyncio.Queue. Producers using await put wait for space. A nonblocking put_nowait raises QueueFull instead. Choose whether the application should wait or explicitly reject excess work. Test saturation with a paused consumer.
