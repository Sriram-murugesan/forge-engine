from pathlib import Path

import pytest
from derrick_engine.contracts import Permission
from derrick_engine.sandbox import Workspace
from derrick_engine.tools import (
    ListFiles,
    ReadFile,
    Tool,
    ToolContext,
    ToolError,
    ToolOutput,
    ToolRegistry,
    WriteFile,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def context(tmp_path: Path) -> ToolContext:
    return ToolContext(Workspace(tmp_path), lambda text: None)


async def run(tool: Tool, context: ToolContext, **arguments: object) -> ToolOutput:  # type: ignore[type-arg]
    return await tool.run(tool.arguments_type.model_validate(arguments), context)


class TestRegistry:
    async def test_add_and_remove(self) -> None:
        registry = ToolRegistry([ReadFile()])
        assert registry.get("read_file") is not None
        registry.unregister("read_file")
        assert registry.get("read_file") is None

    async def test_names_must_be_unique(self) -> None:
        with pytest.raises(ValueError, match="already"):
            ToolRegistry([ReadFile(), ReadFile()])

    async def test_definition_describes_the_arguments(self) -> None:
        definition = ReadFile().definition
        properties = definition.input_schema["properties"]
        assert isinstance(properties, dict)
        assert set(properties) == {"path", "start_line"}
        assert definition.input_schema["additionalProperties"] is False
        assert definition.permissions == {Permission.FILESYSTEM_READ}


class TestReadFile:
    async def test_whole_file(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_text("one\ntwo\n")
        assert await run(ReadFile(), context, path="a") == ToolOutput("one\ntwo\n")

    async def test_empty_file(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").touch()
        assert (await run(ReadFile(), context, path="a")).text == "(empty)"

    async def test_long_file_in_parts(self, tmp_path: Path, context: ToolContext) -> None:
        lines = [f"line {i}" for i in range(1, 5001)]
        (tmp_path / "a").write_text("\n".join(lines))
        seen: list[str] = []
        start, truncated = 1, True
        while truncated:
            output = await run(ReadFile(), context, path="a", start_line=start)
            assert len(output.text) < 20_000
            part = [line for line in output.text.split("\n") if line.startswith("line")]
            seen += part
            start += len(part)
            truncated = output.truncated
        assert seen == lines

    async def test_enormous_line(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_text("x" * 100_000)
        output = await run(ReadFile(), context, path="a")
        assert output.truncated
        assert len(output.text) < 20_000

    async def test_unusual_line_endings(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_bytes("a\x0cb\N{LINE SEPARATOR}c\r\nd".encode())
        assert (await run(ReadFile(), context, path="a", start_line=2)).text == "d"

    async def test_start_past_the_end(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_text("one\n")
        with pytest.raises(ToolError, match="only 1 lines"):
            await run(ReadFile(), context, path="a", start_line=2)

    async def test_binary_file(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_bytes(b"\x7fELF\0")
        with pytest.raises(ToolError, match="not a text file"):
            await run(ReadFile(), context, path="a")

    async def test_missing_file(self, context: ToolContext) -> None:
        with pytest.raises(ToolError, match="No such file"):
            await run(ReadFile(), context, path="nope")


class TestOthers:
    async def test_write(self, tmp_path: Path, context: ToolContext) -> None:
        output = await run(WriteFile(), context, path="d/a", content="é")
        assert output.text == "Wrote 2 bytes to d/a"
        assert (tmp_path / "d/a").read_text() == "é"

    async def test_list(self, tmp_path: Path, context: ToolContext) -> None:
        assert (await run(ListFiles(), context)).text == "(empty)"
        for i in range(1001):
            (tmp_path / f"{i:04}").touch()
        output = await run(ListFiles(), context)
        assert output.truncated
        assert output.text.endswith("0999\n(1001 entries in total)")

    async def test_need_a_workspace(self) -> None:
        with pytest.raises(ToolError, match="no workspace"):
            await run(ListFiles(), ToolContext(None, lambda text: None))
