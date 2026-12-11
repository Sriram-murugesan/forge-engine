from pathlib import Path

import pytest
from derrick_engine.contracts import Permission
from derrick_engine.sandbox import REMOVED, Workspace
from derrick_engine.tools import (
    EditFile,
    FindFiles,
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


class TestEditFile:
    async def test_edit(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_text("one\ntwo\nthree\n")
        await run(EditFile(), context, path="a", old_text="two\n", new_text="2\n2b\n")
        assert (tmp_path / "a").read_text() == "one\n2\n2b\nthree\n"

    @pytest.mark.parametrize(
        ("old", "new", "error"),
        [
            ("nope", "x", "isn't in the file"),
            ("x", "y", "appears 2 times"),
            ("x = 1", "x = 1", "are the same"),
        ],
    )
    async def test_mistakes_change_nothing(
        self, tmp_path: Path, context: ToolContext, old: str, new: str, error: str
    ) -> None:
        (tmp_path / "a").write_text("x = 1\nx = 2\n")
        with pytest.raises(ToolError, match=error):
            await run(EditFile(), context, path="a", old_text=old, new_text=new)
        assert (tmp_path / "a").read_text() == "x = 1\nx = 2\n"

    async def test_everywhere(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_text("x x")
        await run(EditFile(), context, path="a", old_text="x", new_text="y", replace_all=True)
        assert (tmp_path / "a").read_text() == "y y"

    async def test_windows_line_endings_are_kept(
        self, tmp_path: Path, context: ToolContext
    ) -> None:
        (tmp_path / "a").write_bytes(b"one\r\ntwo\r\n")
        await run(EditFile(), context, path="a", old_text="one\ntwo", new_text="1\n2")
        assert (tmp_path / "a").read_bytes() == b"1\r\n2\r\n"

    async def test_other_encodings_are_left_alone(
        self, tmp_path: Path, context: ToolContext
    ) -> None:
        (tmp_path / "a").write_bytes(b"caf\xe9 x")
        with pytest.raises(ToolError, match="UTF-8"):
            await run(EditFile(), context, path="a", old_text="x", new_text="y")
        assert (tmp_path / "a").read_bytes() == b"caf\xe9 x"

    @pytest.mark.parametrize("path", [".env", ".git/config", "DERRICK.md", "../a"])
    async def test_protected_files(self, tmp_path: Path, context: ToolContext, path: str) -> None:
        target = tmp_path / path
        target.parent.mkdir(exist_ok=True)
        target.write_text("x")
        with pytest.raises(ToolError):
            await run(EditFile(), context, path=path, old_text="x", new_text="y")
        assert target.read_text() == "x"

    async def test_secret_placeholder(self, tmp_path: Path, context: ToolContext) -> None:
        (tmp_path / "a").write_text("x")
        with pytest.raises(ToolError, match="real secret"):
            await run(EditFile(), context, path="a", old_text="x", new_text=REMOVED)


class TestFindFiles:
    @pytest.mark.parametrize(
        ("pattern", "expected"),
        [
            ("*.py", "a.py\nsrc/b.py\nsrc/deep/c.py"),
            ("src/*.py", "src/b.py\nsrc/deep/c.py"),
            ("src/**/*.py", "src/b.py\nsrc/deep/c.py"),
            ("**/c.py", "src/deep/c.py"),
            ("./A.PY", "a.py"),
            ("*.rs", "No files match."),
        ],
    )
    async def test_patterns(
        self, tmp_path: Path, context: ToolContext, pattern: str, expected: str
    ) -> None:
        for name in ("a.py", "src/b.py", "src/deep/c.py", "x.txt", "node_modules/d.py"):
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).touch()
        assert (await run(FindFiles(), context, pattern=pattern)).text == expected

    async def test_links_are_not_followed(self, tmp_path: Path) -> None:
        workspace = tmp_path / "w"
        workspace.mkdir()
        (tmp_path / "secret.py").touch()
        (workspace / "link").symlink_to(tmp_path)
        context = ToolContext(Workspace(workspace), lambda text: None)
        assert (await run(FindFiles(), context, pattern="*.py")).text == "No files match."

    async def test_too_many(self, tmp_path: Path, context: ToolContext) -> None:
        for i in range(250):
            (tmp_path / f"{i}.py").touch()
        output = await run(FindFiles(), context, pattern="*.py")
        assert output.truncated
        assert output.text.count(".py") == 200
