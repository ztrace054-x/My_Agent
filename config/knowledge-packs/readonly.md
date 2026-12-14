# TypeScript readonly properties

A readonly property prevents reassignment through that typed reference. It does not recursively freeze nested objects or guard against updates through a mutable alias. For UI state, test whether an earlier snapshot changes after a later edit.
