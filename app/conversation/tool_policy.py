"""Permission check shared by the advisory stub and the controlled executor."""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ExecutionResult:
    allowed: bool
    reason: str


class OwnerAuthorization(Protocol):
    def permits(self, owner_id: str, tool: str, operation_id: str) -> bool: ...


class ToolPolicy:
    def __init__(self, allowed_tools=()):
        self.registry = frozenset(allowed_tools)

    def authorize(self, tool, owner_id, operation_id, authority: OwnerAuthorization):
        if tool not in self.registry:
            return ExecutionResult(False, "unregistered_tool")
        return ExecutionResult(authority.permits(owner_id, tool, operation_id), "owner_decision")
