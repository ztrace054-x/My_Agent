# Request scoped state

A ContextVar stores a value in the current execution context. Its set method returns a token for restoring the previous value. Reset in a finally block so an exception cannot leave an override in the caller. Exercise nested requests and check the outer value returns.
