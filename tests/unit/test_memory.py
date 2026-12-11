from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from derrick_engine.memory import MemoryProblem, MemoryStore
from derrick_engine.sandbox import Workspace
from derrick_engine.storage import Database
from derrick_engine.tools import Remember, ToolContext, ToolError

pytestmark = pytest.mark.anyio


@pytest.fixture
async def memory(anyio_backend: str, tmp_path: Path) -> AsyncGenerator[MemoryStore, None]:
    async with await Database.open(tmp_path / "m.db") as database:
        yield MemoryStore(database)


async def texts(memory: MemoryStore, workspace: Path) -> list[str]:
    return [m.text for m in await memory.list(workspace)]


async def test_add_and_remove(memory: MemoryStore, tmp_path: Path) -> None:
    for text in ("first", "second", "first"):
        await memory.add(tmp_path, text)
    assert await texts(memory, tmp_path) == ["first", "second"]
    await memory.remove((await memory.list(tmp_path))[0].id)
    assert await texts(memory, tmp_path) == ["second"]


async def test_each_workspace_has_its_own(memory: MemoryStore, tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "a")
    await memory.add(tmp_path / "a", "fact")
    assert await texts(memory, tmp_path) == []
    assert await texts(memory, tmp_path / "link") == ["fact"]


async def test_becomes_one_line(memory: MemoryStore, tmp_path: Path) -> None:
    await memory.add(tmp_path, "a\n\n# New section\nb")
    assert await texts(memory, tmp_path) == ["a # New section b"]


@pytest.mark.parametrize("text", [" ", "x" * 501, "key: ghp_" + "a1" * 20])
async def test_refuses(memory: MemoryStore, tmp_path: Path, text: str) -> None:
    with pytest.raises(MemoryProblem):
        await memory.add(tmp_path, text)


async def test_has_a_limit(memory: MemoryStore, tmp_path: Path) -> None:
    for i in range(50):
        await memory.add(tmp_path, f"fact {i}")
    with pytest.raises(MemoryProblem, match="already 50"):
        await memory.add(tmp_path, "one more")


async def test_tool(memory: MemoryStore, tmp_path: Path) -> None:
    tool = Remember(memory)
    context = ToolContext(Workspace(tmp_path), lambda text: None)
    await tool.run(tool.arguments_type(text="use tabs"), context)
    assert await texts(memory, tmp_path) == ["use tabs"]
    with pytest.raises(ToolError):
        await tool.run(tool.arguments_type(text="x" * 501), context)
