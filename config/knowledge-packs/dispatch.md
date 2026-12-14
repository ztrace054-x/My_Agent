# Single dispatch design

functools.singledispatch selects an implementation using the runtime type of the first argument. Unregistered subclasses can inherit a registered implementation through method resolution. Provide an explicit default for unsupported inputs and test an unfamiliar subclass.
