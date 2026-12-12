"""Remembering things for later conversations."""

from pydantic import Field

from derrick_engine.contracts import Permission
from derrick_engine.memory import MemoryProblem, MemoryStore
from derrick_engine.tools.base import Arguments, Tool, ToolContext, ToolError, ToolOutput


class RememberArguments(Arguments):
    text: str = Field(min_length=1, description="One short fact, that makes sense by itself.")


class Remember(Tool[RememberArguments]):
    name = "remember"
    description = (
        "Remember a fact about this workspace in later conversations. Only for lasting things the "
        "user said, such as how they like code to be written."
    )
    permissions = frozenset({Permission.MEMORY_WRITE})
    arguments_type = RememberArguments

    def __init__(self, memory: MemoryStore) -> None:
        self._memory = memory

    async def run(self, arguments: RememberArguments, context: ToolContext) -> ToolOutput:
        try:
            await self._memory.add(context.require_workspace().root, arguments.text)
        except MemoryProblem as exc:
            raise ToolError(str(exc)) from None
        return ToolOutput("Remembered.")
