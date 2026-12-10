"""Keeps track of which tools exist."""

from collections.abc import Iterable, Sequence
from typing import Any

from derrick_engine.tools.base import Tool


class ToolRegistry:
    """Tools can be added and removed at any time."""

    def __init__(self, tools: Iterable[Tool[Any]] = ()) -> None:
        self._tools: dict[str, Tool[Any]] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool[Any]) -> None:
        name = tool.definition.name  # also checks that the definition is valid
        if name in self._tools:
            raise ValueError(f"there is already a tool called {name!r}")
        self._tools[name] = tool

    def unregister(self, name: str) -> None:
        del self._tools[name]

    def get(self, name: str) -> Tool[Any] | None:
        return self._tools.get(name)

    @property
    def all(self) -> Sequence[Tool[Any]]:
        return tuple(self._tools.values())
