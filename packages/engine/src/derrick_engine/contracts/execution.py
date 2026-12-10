"""The outcome of a tool call."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import Field, model_validator

from derrick_engine.contracts._base import Contract, NonEmptyStr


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
