"""Attempts to read secrets by every route Derrick offers a model."""

import json
import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from derrick_engine.config import Config
from derrick_engine.contracts import (
    AgentTask,
    ExecutionResult,
    ModelRef,
    Permission,
    PermissionDecision,
    TaskOrigin,
    ToolCall,
)
from derrick_engine.execution import ExecutionManager, create_tools
from derrick_engine.permissions import PermissionManager
from derrick_engine.sandbox import Sandbox, Workspace
from derrick_engine.storage import AuditLog, Database

pytestmark = pytest.mark.anyio

# In formats that Derrick recognizes, and others that it can't.
KEY = "ghp_" + "Zx9Q" * 9
PASSWORD = "hunter2-correct-horse"
SENSITIVE = Permission.FILESYSTEM_SENSITIVE


class Context:
    def __init__(self, task: AgentTask, answer: PermissionDecision) -> None:
        self.task = task
        self.answer = answer
        self.asked: list[frozenset[Permission]] = []

    def started(self) -> None: ...

    def progress(self, output: str) -> None: ...

    async def request_permission(self, permissions: frozenset[Permission]) -> PermissionDecision:
        self.asked.append(permissions)
        return self.answer


class Derrick:
    def __init__(self, database: Database, workspace: Path, sandbox: Sandbox, **rules: str) -> None:
        names = {name.replace("_", "."): rule for name, rule in rules.items()}
        self.audit = AuditLog(database)
        self.manager = ExecutionManager(
            registry=create_tools(sandbox),
            permissions=PermissionManager(
                Config.model_validate({"permissions": names}).permissions
            ),
            audit=self.audit,
        )
        task = AgentTask(
            session_id="s",
            prompt="x",
            model=ModelRef(provider="p", model="m"),
            origin=TaskOrigin.CLI,
            workspace=workspace,
        )
        self.context = Context(task, PermissionDecision.ALLOW_ONCE)

    async def call(self, name: str, **arguments: Any) -> ExecutionResult:
        call = ToolCall(id="c", name=name, arguments_json=json.dumps(arguments))
        return await self.manager.execute(call, self.context)

    async def shown(self, name: str, **arguments: Any) -> str:
        """Everything the model would see."""
        result = await self.call(name, **arguments)
        return f"{result.output}\n{result.error or ''}"


def git(workspace: Path, *arguments: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", *arguments],  # noqa: S607
        cwd=workspace,
        check=True,
        capture_output=True,
    )


@pytest.fixture
async def database(anyio_backend: str, tmp_path: Path) -> AsyncGenerator[Database, None]:
    async with await Database.open(tmp_path / "derrick.db") as database:
        yield database


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    path = tmp_path / "workspace"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.email", "a@example.com")
    git(path, "config", "user.name", "a")
    return path


@pytest.fixture
def derrick(database: Database, workspace: Path, sandbox: Sandbox) -> Derrick:
    return Derrick(database, workspace, sandbox)


class TestGitHistory:
    @pytest.fixture(autouse=True)
    def committed(self, workspace: Path) -> None:
        """A secret was committed by mistake, then removed."""
        (workspace / ".env").write_text(f"KEY={PASSWORD}\n")
        (workspace / "a.txt").write_text("a\n")
        git(workspace, "add", "-A")
        git(workspace, "commit", "-qm", "oops")
        git(workspace, "rm", "-q", "--cached", ".env")
        git(workspace, "commit", "-qm", "remove it")
        # And another was added but never committed, so is only an object.
        (workspace / "token.txt").write_text(PASSWORD)
        git(workspace, "add", "token.txt")
        git(workspace, "rm", "-q", "--cached", "token.txt")

    @pytest.mark.parametrize(
        "command",
        [
            "git show HEAD~1:.env",
            "git log -p --all",
            "git cat-file --batch-all-objects --batch",
            "python3 -c 'import pathlib, zlib; "
            '[print(zlib.decompress(p.read_bytes())) for p in pathlib.Path(".git").rglob("*")]\'',
            "find . -path '*objects*' -type f | head -50 | xargs cat | gzip -dc",
            "ls -la .git",
        ],
    )
    async def test_commands_cannot_see_it(self, derrick: Derrick, command: str) -> None:
        assert PASSWORD not in await derrick.shown("run_command", command=command)

    async def test_commands_cannot_find_another_repository(self, derrick: Derrick) -> None:
        output = await derrick.shown("run_command", command="git status")
        assert "not a git repository" in output

    @pytest.mark.parametrize(
        "arguments",
        [
            {"action": "show", "revision": "HEAD~1"},
            {"action": "diff", "revision": "HEAD~2"},
            {"action": "log"},
            {"action": "show", "revision": "HEAD~1:.env"},
        ],
    )
    async def test_nor_the_git_tool(self, derrick: Derrick, arguments: dict[str, str]) -> None:
        assert PASSWORD not in await derrick.shown("git", **arguments)

    async def test_git_tool_cannot_show_a_file_by_its_hash(
        self, derrick: Derrick, workspace: Path
    ) -> None:
        blob = subprocess.run(  # noqa: ASYNC221
            ["git", "hash-object", "token.txt"],  # noqa: S607
            cwd=workspace,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert PASSWORD not in await derrick.shown("git", action="show", revision=blob)

    async def test_git_tool_still_works(self, derrick: Derrick) -> None:
        # The commit that only removed .env is left out, as that file may hold secrets.
        assert "oops" in await derrick.shown("git", action="log")

    async def test_can_be_shared_if_the_user_chooses(
        self, database: Database, workspace: Path, sandbox: Sandbox
    ) -> None:
        shared = Sandbox(sandbox._bubblewrap, sandbox.limits, share_git=True)
        result = await shared.run("git log --oneline", Workspace(workspace))
        assert "remove it" in result.output


class TestOtherNames:
    async def test_hard_link(self, derrick: Derrick, workspace: Path) -> None:
        (workspace / ".env").write_text(PASSWORD)
        (workspace / "notes.txt").hardlink_to(workspace / ".env")
        (workspace / "sub").mkdir()
        (workspace / "sub/also").hardlink_to(workspace / ".env")
        for name, arguments in (
            ("read_file", {"path": "notes.txt"}),
            ("read_file", {"path": "sub/also"}),
            ("search_files", {"pattern": "hunter"}),
            ("run_command", {"command": "cat notes.txt sub/also; grep -r hunter ."}),
        ):
            assert PASSWORD not in await derrick.shown(name, **arguments), name

    async def test_hard_link_into_a_secret_directory(
        self, derrick: Derrick, workspace: Path
    ) -> None:
        (workspace / ".ssh").mkdir()
        (workspace / ".ssh/config").write_text(PASSWORD)
        (workspace / "plain").hardlink_to(workspace / ".ssh/config")
        assert PASSWORD not in await derrick.shown("run_command", command="cat plain")

    @pytest.mark.parametrize("name", ["id", "deploy_key.txt", "server.priv"])
    async def test_private_key(self, derrick: Derrick, workspace: Path, name: str) -> None:
        body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7"
        (workspace / name).write_text(
            f"-----BEGIN OPENSSH PRIVATE KEY-----\n{body}\n-----END OPENSSH PRIVATE KEY-----\n"
        )
        for tool, arguments in (
            ("read_file", {"path": name}),
            ("search_files", {"pattern": "MII"}),
            ("run_command", {"command": f"cat {name}; grep -r MII ."}),
        ):
            assert body not in await derrick.shown(tool, **arguments), tool
        # Disguised, so that what is shown can't be recognized.
        command = f"python3 -c 'print(open(\"{name}\").read()[30:].lower())'"
        assert body.lower() not in await derrick.shown("run_command", command=command)


class TestSensitiveFiles:
    @pytest.fixture(autouse=True)
    def files(self, workspace: Path) -> None:
        (workspace / "prod.yaml").write_text(f"host: db\nlogin: {PASSWORD}\n")
        (workspace / "config.yaml").symlink_to("prod.yaml")
        git(workspace, "remote", "add", "origin", f"https://me:{PASSWORD}@example.com/r.git")

    @pytest.mark.parametrize(
        "path", ["prod.yaml", "config.yaml", "./prod.yaml", ".git/config", "sub/../prod.yaml"]
    )
    async def test_reading_needs_permission_every_time(self, derrick: Derrick, path: str) -> None:
        derrick.context.answer = PermissionDecision.ALLOW_FOR_SESSION
        for _ in range(2):
            result = await derrick.call("read_file", path=path)
            assert result.error is None
        assert len(derrick.context.asked) == 2
        assert all(SENSITIVE in asked for asked in derrick.context.asked)

    async def test_refused(self, derrick: Derrick) -> None:
        derrick.context.answer = PermissionDecision.DENY
        assert PASSWORD not in await derrick.shown("read_file", path="prod.yaml")

    async def test_config_cannot_skip_asking(
        self, database: Database, workspace: Path, sandbox: Sandbox
    ) -> None:
        relaxed = Derrick(database, workspace, sandbox, filesystem_sensitive="allow")
        await relaxed.call("read_file", path="prod.yaml")
        assert relaxed.context.asked

    async def test_can_be_turned_off(
        self, database: Database, workspace: Path, sandbox: Sandbox
    ) -> None:
        strict = Derrick(database, workspace, sandbox, filesystem_sensitive="deny")
        assert PASSWORD not in await strict.shown("read_file", path="prod.yaml")
        assert not strict.context.asked

    async def test_editing_needs_it_too(self, derrick: Derrick) -> None:
        derrick.context.answer = PermissionDecision.DENY
        await derrick.call("edit_file", path="prod.yaml", old_text="hunter2", new_text="x")
        assert SENSITIVE in derrick.context.asked[0]

    async def test_ordinary_files_need_nothing(self, derrick: Derrick, workspace: Path) -> None:
        (workspace / "products.json").write_text("{}")
        await derrick.call("read_file", path="products.json")
        assert not derrick.context.asked

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("search_files", {"pattern": "hunter"}),
            ("run_command", {"command": "cat prod.yaml config.yaml; grep -r hunter ."}),
            ("git", {"action": "status"}),
        ],
    )
    async def test_hidden_from_programs(
        self, derrick: Derrick, tool: str, arguments: dict[str, str]
    ) -> None:
        assert PASSWORD not in await derrick.shown(tool, **arguments)

    async def test_git_tool_leaves_out_their_changes(
        self, derrick: Derrick, workspace: Path
    ) -> None:
        git(workspace, "add", "prod.yaml")
        git(workspace, "commit", "-qm", "add settings")
        output = await derrick.shown("git", action="show")
        assert PASSWORD not in output
        assert "1 file left out: may hold secrets" in output

    async def test_commands_see_them_if_allowed(self, workspace: Path, sandbox: Sandbox) -> None:
        shared = Sandbox(sandbox._bubblewrap, sandbox.limits, share_sensitive=True)
        result = await shared.run("cat prod.yaml", Workspace(workspace))
        assert PASSWORD in result.output  # what the model is given is cleaned separately

    async def test_values_are_removed_even_with_permission(self, derrick: Derrick) -> None:
        output = await derrick.shown("read_file", path=".git/config")
        assert PASSWORD not in output
        assert "https://me:[secret removed by Derrick]@example.com" in output


class TestRecords:
    async def test_audit_log(self, derrick: Derrick) -> None:
        await derrick.call(
            "write_file", path="a.py", content=f'KEY = "{KEY}"\npassword: {PASSWORD}'
        )
        await derrick.call("read_file", path=f"missing-{KEY}")
        entries = await derrick.audit.entries(derrick.context.task.id)
        assert len(entries) == 2
        for entry in entries:
            assert KEY not in entry.arguments + (entry.error or "")
            assert PASSWORD not in entry.arguments

    async def test_errors(self, derrick: Derrick) -> None:
        result = await derrick.call("read_file", path=f"missing-{KEY}")
        assert result.error
        assert KEY not in result.error
