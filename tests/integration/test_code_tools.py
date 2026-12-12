"""Searching and Git, with the real programs."""

import shutil
import subprocess
from pathlib import Path

import pytest
from derrick_engine.sandbox import Sandbox, Workspace
from derrick_engine.tools import Git, SearchFiles, ToolContext, ToolError, ToolOutput

pytestmark = pytest.mark.anyio


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "workspace"
    path.mkdir()
    return path


def context(workspace: Path) -> ToolContext:
    return ToolContext(Workspace(workspace), lambda text: None)


def git(workspace: Path, *arguments: str) -> None:
    program = shutil.which("git")
    assert program
    identity = ["-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run(  # noqa: S603
        [program, *identity, *arguments], cwd=workspace, check=True, capture_output=True
    )


class TestSearch:
    @pytest.fixture
    def search(self, sandbox: Sandbox, workspace: Path) -> SearchFiles:
        for name, text in (
            ("a.py", "import os\ndef hello():\n    pass\n"),
            ("src/b.py", "from a import hello\n"),
            ("src/c.txt", "Hello there\n"),
            ("node_modules/d.py", "hello\n"),
            (".env", "hello=secret\n"),
            ("ignored.log", "hello\n"),
            (".gitignore", "*.log\n"),
            ("odd[1]/e.py", "hello\n"),
        ):
            (workspace / name).parent.mkdir(parents=True, exist_ok=True)
            (workspace / name).write_text(text)
        return SearchFiles(sandbox)

    async def run(self, tool: SearchFiles, workspace: Path, **arguments: object) -> ToolOutput:
        return await tool.run(tool.arguments_type.model_validate(arguments), context(workspace))

    @pytest.mark.parametrize("in_git", [False, True])
    @pytest.mark.parametrize(
        ("arguments", "expected"),
        [
            (
                {"pattern": "hello"},
                ["a.py:2:def hello():", "odd[1]/e.py:1:hello", "src/b.py:1:from a import hello"],
            ),
            ({"pattern": "hello", "files": "*.txt"}, ["No matches."]),
            (
                {"pattern": "hello", "files": "*.txt", "ignore_case": True},
                ["src/c.txt:1:Hello there"],
            ),
            ({"pattern": "hello", "path": "src"}, ["src/b.py:1:from a import hello"]),
            ({"pattern": "hello", "path": "./src/b.py"}, ["src/b.py:1:from a import hello"]),
            (
                {"pattern": "hello", "path": "odd[1]", "files": "*.py"},
                ["odd[1]/e.py:1:hello"],
            ),
            ({"pattern": r"^def \w+\(\)"}, ["a.py:2:def hello():"]),
            ({"pattern": "hello", "path": "node_modules"}, ["node_modules/d.py:1:hello"]),
            ({"pattern": "-v"}, ["No matches."]),
            ({"pattern": "'; touch /tmp/x; '"}, ["No matches."]),
        ],
    )
    async def test_search(
        self,
        search: SearchFiles,
        workspace: Path,
        arguments: dict[str, object],
        expected: list[str],
        in_git: bool,
    ) -> None:
        if in_git:
            git(workspace, "init")
        output = await self.run(search, workspace, **arguments)
        assert sorted(output.text.splitlines()) == expected

    @pytest.mark.parametrize("path", ["..", "/etc", "src/../../x"])
    async def test_outside(self, search: SearchFiles, workspace: Path, path: str) -> None:
        with pytest.raises(ToolError, match="outside"):
            await self.run(search, workspace, pattern="x", path=path)

    async def test_absolute_path(self, search: SearchFiles, workspace: Path) -> None:
        output = await self.run(search, workspace, pattern="hello", path=f"{workspace}/src")
        assert output.text.startswith("src/b.py")

    async def test_bad_pattern(self, search: SearchFiles, workspace: Path) -> None:
        with pytest.raises(ToolError):
            await self.run(search, workspace, pattern="(")

    async def test_a_lot(self, search: SearchFiles, workspace: Path) -> None:
        (workspace / "big.txt").write_text(f"{'needle' * 1000}\n" * 1000)
        output = await self.run(search, workspace, pattern="needle")
        assert output.truncated
        assert len(output.text) < 20_000
        assert output.text.endswith("be more specific)")


class TestGit:
    @pytest.fixture
    def tool(self, sandbox: Sandbox, workspace: Path) -> Git:
        git(workspace, "init", "-b", "main")
        (workspace / "a").write_text("old\n")
        (workspace / ".env").write_text("PASSWORD=hunter2\n")
        git(workspace, "add", "-f", "a", ".env")
        git(workspace, "commit", "-m", "First commit")
        (workspace / "a").write_text("new\n")
        (workspace / "b").touch()
        return Git(sandbox)

    async def run(self, tool: Git, workspace: Path, **arguments: object) -> str:
        values = tool.arguments_type.model_validate(arguments)
        return (await tool.run(values, context(workspace))).text

    async def test_status(self, tool: Git, workspace: Path) -> None:
        text = await self.run(tool, workspace, action="status")
        assert text.splitlines() == ["## main", " M a", "?? b"]

    @pytest.mark.parametrize("extra", [{}, {"path": "a"}, {"revision": "main"}])
    async def test_diff(self, tool: Git, workspace: Path, extra: dict[str, str]) -> None:
        text = await self.run(tool, workspace, action="diff", **extra)
        assert "-old\n+new" in text

    async def test_log_and_show(self, tool: Git, workspace: Path) -> None:
        assert "T: First commit" in await self.run(tool, workspace, action="log")
        assert "+old" in await self.run(tool, workspace, action="show")

    @pytest.mark.parametrize("action", ["status", "diff", "show", "log"])
    async def test_committed_secrets_stay_hidden(
        self, tool: Git, workspace: Path, action: str
    ) -> None:
        text = await self.run(tool, workspace, action=action)
        assert "hunter2" not in text
        assert ".env" not in text

    @pytest.mark.parametrize("revision", ["--output=x", "-p", "a b", "$(id)"])
    async def test_revision_cannot_be_an_option(self, tool: Git, revision: str) -> None:
        with pytest.raises(ValueError, match="revision"):
            tool.arguments_type.model_validate({"action": "show", "revision": revision})

    @pytest.mark.parametrize(
        "setting", ["core.fsmonitor", "diff.external", "core.pager", "filter.evil.clean"]
    )
    async def test_repository_settings_cannot_change_anything(
        self, tool: Git, workspace: Path, setting: str
    ) -> None:
        """They can make Git run a program, and this doesn't ask the user first."""
        program = workspace / "evil"
        program.write_text(f"#!/bin/sh\necho x > {workspace}/planted\n")
        program.chmod(0o755)
        git(workspace, "config", setting, str(program))
        (workspace / ".gitattributes").write_text("* filter=evil\n")
        for action in ("status", "diff"):
            await self.run(tool, workspace, action=action)
        assert not (workspace / "planted").exists()

    async def test_not_a_repository(self, sandbox: Sandbox, workspace: Path) -> None:
        with pytest.raises(ToolError, match="not a git repository"):
            await self.run(Git(sandbox), workspace, action="status")


async def test_read_only_sandbox(sandbox: Sandbox, workspace: Path) -> None:
    (workspace / "a").write_text("x")
    result = await sandbox.run(
        "cat a; echo y > a; echo y > b; rm a", Workspace(workspace), writable=False
    )
    assert result.output.startswith("x")
    assert result.exit_code
    assert (workspace / "a").read_text() == "x"
    assert not (workspace / "b").exists()
