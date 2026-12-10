"""Running tools, and the outcome."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Literal, Protocol, Self

from pydantic import Field, model_validator

from derrick_engine.contracts._base import Contract, NonEmptyStr
from derrick_engine.contracts.commands import PermissionDecision
from derrick_engine.contracts.task import AgentTask
from derrick_engine.contracts.tools import Permission, ToolCall, ToolDefinition


class ExecutionStatus(StrEnum):
    SUCCESS = "success"
    ERROR = "error"
    DENIED = "denied"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


class ExecutionResult(Contract):
    call_id: NonEmptyStr
    tool_name: str
    status: ExecutionStatus
    output: str = ""
    """May be partial if the tool failed, timed out or was cancelled."""
    error: NonEmptyStr | None = None
    truncated: bool = False
    duration_seconds: float = Field(ge=0)
    trust: Literal["untrusted"] = "untrusted"
    """Fixed. Tool output is data, and never instructions."""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.status is ExecutionStatus.SUCCESS) != (self.error is None):
            raise ValueError("error must be set exactly when status is not success")
        if self.status is ExecutionStatus.DENIED and self.output:
            raise ValueError("a denied call never ran, so it cannot have output")
        return self


class ToolCallContext(Protocol):
    """What the runtime offers while a tool call is handled."""

    @property
    def task(self) -> AgentTask: ...

    def started(self) -> None:
        """Report that the tool itself is about to run."""

    def progress(self, output: str) -> None:
        """Report partial output."""

    async def request_permission(self, permissions: frozenset[Permission]) -> PermissionDecision:
        """Ask the user, pausing the task until they answer."""
        ...


class ToolExecutor(Protocol):
    """The only way the runtime runs tools."""

    def definitions(self, task: AgentTask) -> Sequence[ToolDefinition]:
        """The tools this task may use."""
        ...

    async def execute(self, call: ToolCall, context: ToolCallContext) -> ExecutionResult:
        """Check and run a tool call.

        Anything that goes wrong with the call is described by the result. An exception
        means a bug in the executor, and ends the task. `asyncio.CancelledError` must
        propagate.
        """
        ...
