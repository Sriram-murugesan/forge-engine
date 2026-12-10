"""The interface that every tool implements."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from derrick_engine.contracts import Permission, ToolDefinition
from derrick_engine.sandbox import Workspace


class ToolError(Exception):
    """A tool could not do what was asked. The message is shown to the model."""


@dataclass(frozen=True)
class ToolOutput:
    text: str
    truncated: bool = False
    error: str | None = None
    """Set if the tool failed but has output worth showing. Otherwise raise `ToolError`."""


@dataclass(frozen=True)
class ToolContext:
    workspace: Workspace | None
    report_progress: Callable[[str], None]

    def require_workspace(self) -> Workspace:
        if self.workspace is None:
            raise ToolError("this task has no workspace")
        return self.workspace


class Arguments(BaseModel):
    """Base for a tool's arguments, which become its input schema."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Tool[A: Arguments](ABC):
    """Something a model can do.

    Only `derrick_engine.execution` may call `run`, because it checks permission first.
    """

    name: ClassVar[str]
    description: ClassVar[str]
    permissions: ClassVar[frozenset[Permission]]
    timeout_seconds: ClassVar[float] = 30
    arguments_type: type[A]

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name,
            description=self.description,
            input_schema=self.arguments_type.model_json_schema(),
            permissions=self.permissions,
            timeout_seconds=self.timeout_seconds,
        )

    @abstractmethod
    async def run(self, arguments: A, context: ToolContext) -> ToolOutput:
        """Do it. On cancellation, stop everything that was started."""
