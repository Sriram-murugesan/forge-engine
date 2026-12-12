"""Doing one task, without a conversation."""

from collections.abc import Collection
from pathlib import Path

from derrick_engine.contracts import (
    AgentEvent,
    ContextShortened,
    ModelCallFailed,
    ModelRef,
    Permission,
    PermissionDecision,
    PermissionRequested,
    ResolvePermission,
    StartTask,
    TaskCancelled,
    TaskCompleted,
    TaskFailed,
    ToolCallRequested,
    ToolExecutionFinished,
    new_id,
)
from derrick_engine.host import Engine, UndoError

from derrick_cli.auth import with_hint
from derrick_cli.permission import summarize
from derrick_cli.terminal import Terminal
from derrick_cli.text import warn_if_secret


async def run_task(
    engine: Engine,
    terminal: Terminal,
    *,
    prompt: str,
    model: ModelRef,
    workspace: Path | None,
    allowed: Collection[str],
) -> str | None:
    """Return the answer, or None if the task failed. Progress goes to the terminal.

    Nobody is there to ask, so only tools in `allowed` may do what needs permission, and only
    if it can be undone.
    """
    warn_if_secret(terminal, prompt)
    session_id = new_id()
    answer = await _follow(engine, terminal, prompt, model, workspace, allowed, session_id)
    if workspace is not None:
        await _report_changes(engine, terminal, workspace, session_id)
    return answer


async def _report_changes(
    engine: Engine, terminal: Terminal, workspace: Path, session_id: str
) -> None:
    """Say how to undo, since a model can be misled into changing what it shouldn't."""
    try:
        plan = await engine.undo.preview(workspace)
    except UndoError:
        return
    if plan is not None and plan.session_id == session_id:
        terminal.say("Derrick changed files. To put them back: derrick, then /undo", "dim")


async def _follow(
    engine: Engine,
    terminal: Terminal,
    prompt: str,
    model: ModelRef,
    workspace: Path | None,
    allowed: Collection[str],
    session_id: str,
) -> str | None:
    with engine.runtime.subscribe() as events:
        engine.runtime.send(
            StartTask(
                request_id=new_id(),
                session_id=session_id,
                prompt=prompt,
                model=model,
                workspace=workspace,
            )
        )
        async for event in events:
            match event:
                case PermissionRequested():
                    decision = PermissionDecision.DENY
                    if event.call.name not in allowed:
                        terminal.say(f"To let it do this: --allow {event.call.name}", "yellow")
                    elif Permission.FILESYSTEM_IRREVERSIBLE in event.permissions:
                        terminal.say("Derrick couldn't undo this, so won't do it.", "yellow")
                    elif Permission.FILESYSTEM_SENSITIVE in event.permissions:
                        terminal.say("That file may hold secrets, so needs a chat.", "yellow")
                    else:
                        decision = PermissionDecision.ALLOW_ONCE
                    engine.runtime.send(
                        ResolvePermission(
                            task_id=event.task_id,
                            permission_request_id=event.permission_request_id,
                            decision=decision,
                        )
                    )
                case TaskCompleted():
                    return event.text
                case TaskFailed():
                    terminal.error(with_hint(event.message, event.provider_error))
                    return None
                case TaskCancelled():
                    return None
                case _:
                    _report(event, terminal)
    return None


def _report(event: AgentEvent, terminal: Terminal) -> None:
    match event:
        case ToolCallRequested():
            terminal.say(f"● {summarize(event.call)}")
        case ToolExecutionFinished() if event.result.error:
            terminal.say(event.result.error, "yellow", indent=2)
        case ModelCallFailed() if event.will_retry:
            terminal.say("The model's answer was unusable. Trying again…", "yellow")
        case ContextShortened():
            terminal.say("The task is getting long, so Derrick summarized the start.", "dim")
        case _:
            pass
