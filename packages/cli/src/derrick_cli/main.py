"""The `derrick` command."""

import asyncio
import logging
import os
import sys
from collections.abc import Callable, Coroutine
from importlib.metadata import version
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml
from derrick_engine.config import (
    ConfigError,
    PermissionRule,
    config_dir,
    load_api_keys,
    load_config,
    set_default_model,
)
from derrick_engine.contracts import Permission, ProviderError, TaskOrigin
from derrick_engine.host import open_engine
from derrick_engine.instructions import (
    WORKSPACE_FILE,
    InstructionError,
    read_workspace_instructions,
)
from derrick_engine.sandbox import Workspace, WorkspaceError
from derrick_engine.sessions import SessionError, SessionInfo, SessionStore
from derrick_engine.storage import Database, StorageError, data_dir
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from derrick_cli.chat import Chat
from derrick_cli.doctor import Doctor
from derrick_cli.logo import logo
from derrick_cli.models import UsageError, default_model, parse_model
from derrick_cli.run import run_task
from derrick_cli.setup import set_up
from derrick_cli.terminal import ORANGE, Terminal
from derrick_cli.text import clean

# Local variables in a traceback could include API keys.
app = typer.Typer(
    help="Derrick, an AI agent that works with any model.",
    pretty_exceptions_enable=False,
    add_completion=False,
)
models_app = typer.Typer(help="Choose which model to use.", no_args_is_help=True)
tools_app = typer.Typer(help="See what Derrick can do.", no_args_is_help=True)
sessions_app = typer.Typer(help="Saved conversations.", no_args_is_help=True)
app.add_typer(models_app, name="models")
app.add_typer(tools_app, name="tools")
app.add_typer(sessions_app, name="sessions")

terminal = Terminal()

_DESTRUCTIVE = frozenset({Permission.FILESYSTEM_DESTROY, Permission.PROCESS_EXECUTE})

ModelOption = Annotated[
    str | None, typer.Option("--model", "-m", help="Use this provider/model, just this time.")
]
WorkspaceOption = Annotated[
    Path | None,
    typer.Option("--workspace", "-w", help="The project to work on. Normally this directory."),
]
ContinueOption = Annotated[
    bool, typer.Option("--continue", "-c", help="Continue this project's latest conversation.")
]
ResumeOption = Annotated[
    str | None,
    typer.Option("--resume", "-r", help="Continue a conversation, by its ID.", metavar="ID"),
]


def main() -> None:
    _log_to_file()
    app()


def _log_to_file() -> None:
    """Otherwise warnings would appear in the middle of a conversation."""
    try:
        directory = data_dir()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / "derrick.log"
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        handler: logging.Handler = RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=1, delay=True, encoding="utf-8"
        )
    except OSError:
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(handlers=[handler], level=logging.WARNING)


def _run(work: Coroutine[Any, Any, None], terminal: Terminal = terminal) -> None:
    """Run a command, explaining any problem in one line."""
    try:
        asyncio.run(work)
    except (
        ConfigError, ProviderError, SessionError, StorageError, UsageError, WorkspaceError
    ) as exc:  # fmt: skip
        terminal.error(str(exc))
        raise typer.Exit(1) from None
    except (KeyboardInterrupt, EOFError):
        terminal.say()
        raise typer.Exit(130) from None


@app.callback(invoke_without_command=True)
def start(
    context: typer.Context,
    model: ModelOption = None,
    workspace: WorkspaceOption = None,
    continue_: ContinueOption = False,
    resume: ResumeOption = None,
) -> None:
    """Without a command, starts a chat."""
    if context.invoked_subcommand is None:
        _run(_chat(model, workspace, continue_, resume))


@app.command()
def chat(
    model: ModelOption = None,
    workspace: WorkspaceOption = None,
    continue_: ContinueOption = False,
    resume: ResumeOption = None,
) -> None:
    """Chat with Derrick about a project."""
    _run(_chat(model, workspace, continue_, resume))


@app.command()
def run(
    prompt: Annotated[str, typer.Argument(help='What to do, or "-" to read it from the input.')],
    model: ModelOption = None,
    workspace: WorkspaceOption = None,
    allow: Annotated[
        list[str] | None,
        typer.Option(help="Let Derrick use a tool that needs permission. Can be repeated."),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Let it change files. Commands need --allow run_command."),
    ] = False,
) -> None:
    """Do one task, without asking anything. For scripts.

    The answer goes to standard output, and everything else to standard error.
    """
    progress = Terminal(Console(stderr=True, highlight=False))
    _run(_run_once(progress, prompt, model, workspace, allow or [], yes), progress)


async def _run_once(
    progress: Terminal,
    prompt: str,
    model: str | None,
    directory: Path | None,
    allow: list[str],
    yes: bool,
) -> None:
    if prompt == "-":
        prompt = sys.stdin.read()
    if not prompt.strip():
        raise UsageError("say what to do")
    config = load_config()
    chosen = parse_model(model, config) if model else default_model(config)
    workspace = _find_workspace(directory)
    async with open_engine(config, TaskOrigin.CLI) as engine:
        names = {tool.name for tool, _ in engine.tools} - {"remember"}
        if unknown := set(allow) - names:
            raise UsageError(f"--allow can't be {min(unknown)!r}. Try: {', '.join(sorted(names))}")
        allowed = set(allow)
        if yes:
            # A command could delete anything, so has to be allowed by name.
            allowed |= names - {
                tool.name for tool, _ in engine.tools if tool.permissions & _DESTRUCTIVE
            }
        if workspace is None:
            progress.say("This directory is too broad or private to work in.", "yellow")
        elif _has_unapproved_instructions(engine.approvals.is_approved, workspace):
            progress.say(
                f"Ignoring {WORKSPACE_FILE}, because you haven't approved it in a chat.", "yellow"
            )
        answer = await run_task(
            engine,
            progress,
            prompt=prompt,
            model=chosen,
            workspace=workspace,
            allowed=allowed,
        )
    if answer is None:
        raise typer.Exit(1)
    sys.stdout.write(f"{clean(answer)}\n")


def _has_unapproved_instructions(is_approved: Callable[[Path, str], bool], workspace: Path) -> bool:
    try:
        text = read_workspace_instructions(workspace)
    except InstructionError:
        return True
    return bool(text) and not is_approved(workspace, text)


async def _chat(
    model: str | None, directory: Path | None, continue_: bool, resume: str | None
) -> None:
    if not terminal.interactive:
        raise UsageError("chatting needs a terminal")
    if continue_ and resume:
        raise UsageError("use either --continue or --resume")
    if resume and directory:
        raise UsageError("a conversation already has its own project, so leave out --workspace")
    config = load_config()
    chosen = parse_model(model, config) if model else default_model(config)
    workspace = _find_workspace(directory)

    async with open_engine(config, TaskOrigin.CLI) as engine:
        session: SessionInfo | None = None
        if resume:
            session = await engine.sessions.get(resume)
            workspace = _find_workspace(session.workspace) if session.workspace else None
        elif continue_:
            session = await engine.sessions.latest(workspace)
            if session is None:
                raise UsageError("there is no earlier conversation about this project")

        _welcome(f"{chosen.provider}/{chosen.model}", workspace)
        if workspace is None:
            terminal.say(
                "This directory is too broad or private to work in, so Derrick can't use files "
                "or commands. Start it in a project's directory instead.",
                "yellow",
            )
        if engine.sandbox is None:
            terminal.say("Commands are turned off. To find out why: derrick doctor", "yellow")
        if session:
            terminal.say(f"Continuing: {session.title}", "dim")
        await Chat(
            engine,
            terminal,
            model=chosen,
            workspace=workspace,
            session_id=session.id if session else None,
        ).run()


def _welcome(model: str, workspace: Path | None) -> None:
    details = Text()
    details.append("Derrick", f"bold {ORANGE}")
    details.append(f" v{version('derrick-cli')}\n\n", "dim")
    for label, value in (("Model", model), ("Project", _short(workspace) if workspace else "none")):
        details.append(f"{label:<9}", "dim")
        details.append(f"{clean(value)}\n")
    details.append("\nAsk for anything, or type / to see commands.\n", "")
    details.append("Derrick asks before changing files or running commands.", "dim")
    picture = logo(terminal.console)
    grid = Table.grid(padding=(0, 3))
    if picture:
        grid.add_column(no_wrap=True)
        grid.add_column(vertical="middle")
        grid.add_row(picture, details)
    else:
        grid.add_row(details)
    terminal.show(Panel(grid, border_style=ORANGE, padding=(0, 2), expand=False))


def _short(path: Path) -> str:
    home = Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def _find_workspace(directory: Path | None) -> Path | None:
    """Check a directory. If the user didn't choose one, do without if it's unsuitable."""
    try:
        return Workspace(directory or Path.cwd()).root
    except WorkspaceError:
        if directory is not None:
            raise
        return None


@app.command()
def init() -> None:
    """Set Derrick up."""
    if not terminal.interactive:
        raise typer.Exit(_fail("setting up needs a terminal"))
    _run(set_up(terminal))


@app.command()
def doctor() -> None:
    """Find out what's wrong."""
    examination = Doctor(terminal)
    _run(examination.examine())
    if not examination.healthy:
        raise typer.Exit(1)


@app.command()
def config() -> None:
    """Show your settings."""

    async def show() -> None:
        settings = load_config()
        keys = load_api_keys(settings)
        path = config_dir() / "config.yaml"
        terminal.say(f"# {path}" + ("" if path.exists() else " (doesn't exist, so defaults)"))
        values = settings.model_dump(mode="json", exclude_none=True)
        terminal.say(yaml.safe_dump(values, sort_keys=False).rstrip())
        terminal.say(f"# API keys found: {', '.join(sorted(keys)) or 'none'}")

    _run(show())


@models_app.command("list")
def list_models(
    provider: Annotated[str | None, typer.Argument(help="Only this provider.")] = None,
    search: Annotated[str, typer.Option("--search", "-s", help="Part of a name.")] = "",
) -> None:
    """List the models you can use."""

    async def show() -> None:
        settings = load_config()
        if provider and provider not in settings.providers:
            raise UsageError(f"there is no provider called {provider!r}")
        chosen = settings.default_model
        async with open_engine(settings, TaskOrigin.CLI) as engine:
            names = [provider] if provider else list(settings.providers)
            found = await asyncio.gather(
                *(engine.list_models(name) for name in names), return_exceptions=True
            )
        for name, models in zip(names, found, strict=True):
            terminal.say(name, "bold")
            if isinstance(models, ProviderError):
                terminal.say(str(models), "yellow", indent=2)
                continue
            if isinstance(models, BaseException):
                raise models
            matching = [model for model in sorted(models) if search.lower() in model.lower()]
            for model in matching:
                is_default = chosen and (chosen.provider, chosen.model) == (name, model)
                terminal.say(
                    f"{name}/{model}" + (" (default)" if is_default else ""),
                    "green" if is_default else "",
                    indent=2,
                )
            if not matching:
                terminal.say("none", "dim", indent=2)

    _run(show())


@models_app.command("use")
def use_model(
    model: Annotated[str, typer.Argument(help="provider/model, as in ollama/qwen3:4b")],
) -> None:
    """Choose the model to use from now on."""

    async def use() -> None:
        chosen = parse_model(model, load_config())
        set_default_model(chosen)
        terminal.say(f"Derrick will use {chosen.provider}/{chosen.model}.", "green")

    _run(use())


@tools_app.command("list")
def list_tools() -> None:
    """List Derrick's tools, and whether they need your permission."""
    words = {
        PermissionRule.ALLOW: "allowed",
        PermissionRule.ASK: "asks first",
        PermissionRule.DENY: "turned off",
    }

    async def show() -> None:
        async with open_engine(load_config(), TaskOrigin.CLI) as engine:
            table = Table(box=None, pad_edge=False)
            for heading in ("Tool", "Permission", "What it does"):
                table.add_column(heading)
            for tool, rule in engine.tools:
                table.add_row(tool.name, words[rule], Text(clean(tool.description)))
            terminal.console.print(table)
            if engine.sandbox is None:
                terminal.say("Commands are turned off. To find out why: derrick doctor", "yellow")

    _run(show())


@sessions_app.command("list")
def list_sessions() -> None:
    """List recent conversations."""

    async def show() -> None:
        async with await Database.open() as database:
            sessions = await SessionStore(database, TaskOrigin.CLI).list()
        if not sessions:
            terminal.say("There are none yet.")
            return
        table = Table(box=None, pad_edge=False)
        for heading in ("ID", "Last used", "Project", "Began with"):
            table.add_column(heading)
        for session in sessions:
            table.add_row(
                session.id[:8],
                f"{session.updated_at.astimezone():%Y-%m-%d %H:%M}",
                Text(clean(session.workspace.name if session.workspace else "")),
                Text(clean(session.title)),
            )
        terminal.console.print(table)
        terminal.say("To continue one: derrick --resume ID", "dim")

    _run(show())


@sessions_app.command("delete")
def delete_session(
    session_id: Annotated[str, typer.Argument(metavar="ID")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Don't ask.")] = False,
) -> None:
    """Delete a conversation."""

    async def delete() -> None:
        async with await Database.open() as database:
            store = SessionStore(database, TaskOrigin.CLI)
            session = await store.get(session_id)
            if not yes and not typer.confirm(f"Delete {clean(session.title)!r}?"):
                return
            await store.delete(session.id)
            terminal.say("Deleted.")

    _run(delete())


def _fail(message: str) -> int:
    terminal.error(message)
    return 1
