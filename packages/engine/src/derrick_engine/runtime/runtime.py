"""Starts, controls and finishes tasks."""

import asyncio
import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Self, assert_never

from derrick_engine.context import Conversation
from derrick_engine.contracts import (
    AgentCommand,
    AgentTask,
    CancelTask,
    FailureReason,
    ProviderError,
    ResolvePermission,
    StartTask,
    TaskOrigin,
    ToolExecutor,
)
from derrick_engine.events import EventBus, Subscription
from derrick_engine.instructions import InstructionError
from derrick_engine.providers import ModelRouter
from derrick_engine.runtime.run import TaskRun, TaskStoppedError

logger = logging.getLogger(__name__)


class CommandError(Exception):
    """A command could not be carried out. The message is safe to show."""


class AgentRuntime:
    """Carries out commands from one interface, reporting progress as events.

    Use as an async context manager, or call `aclose`. Must be used from one event loop.
    """

    def __init__(
        self,
        *,
        models: ModelRouter,
        tools: ToolExecutor,
        origin: TaskOrigin,
        is_trusted: Callable[[Path], bool] = lambda workspace: False,
        user_directory: Path | None = None,
    ) -> None:
        """
        `origin` is the interface this process serves. `is_trusted` says whether the user
        has approved a workspace, so that its instructions may be followed.
        `user_directory` holds the user's own, and defaults to the config directory.
        """
        self._models = models
        self._tools = tools
        self._origin = origin
        self._is_trusted = is_trusted
        self._user_directory = user_directory
        self._bus = EventBus()
        self._runs: dict[str, TaskRun] = {}
        self._handles: dict[str, asyncio.Task[str]] = {}
        # Kept in memory until Milestone 5 saves them.
        self._conversations: dict[str, Conversation] = {}
        self._closed = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Cancel every task and end every subscription."""
        self._closed = True
        handles = tuple(self._handles.values())
        for handle in handles:
            handle.cancel()
        await asyncio.gather(*handles, return_exceptions=True)
        self._bus.close()

    def subscribe(self) -> Subscription:
        """Receive events from now on. Subscribe before starting a task."""
        return self._bus.subscribe()

    @property
    def active_tasks(self) -> tuple[AgentTask, ...]:
        return tuple(run.task for run in self._runs.values())

    def send(self, command: AgentCommand) -> None:
        """Carry out a command, or raise `CommandError`.

        Returns at once. What happens next is reported by events.
        """
        if self._closed:
            raise CommandError("the runtime is closed")
        match command:
            case StartTask():
                self._start(command)
            case CancelTask():
                self._run(command.task_id)
                self._handles[command.task_id].cancel()
            case ResolvePermission():
                run = self._run(command.task_id)
                if not run.resolve_permission(command.permission_request_id, command.decision):
                    raise CommandError("that permission request is not waiting for an answer")
            case _:
                assert_never(command)

    def _run(self, task_id: str) -> TaskRun:
        try:
            return self._runs[task_id]
        except KeyError:
            raise CommandError("no such task is running") from None

    def _start(self, command: StartTask) -> None:
        if any(task.session_id == command.session_id for task in self.active_tasks):
            raise CommandError("this session is already running a task")
        if self._origin is TaskOrigin.BROWSER and command.workspace is not None:
            raise CommandError("browser tasks cannot use a workspace")

        task = AgentTask(
            session_id=command.session_id,
            prompt=command.prompt,
            model=command.model,
            origin=self._origin,
            workspace=command.workspace,
            limits=command.limits,
        )
        trusted = task.workspace if task.workspace and self._is_trusted(task.workspace) else None
        conversation = self._conversations.setdefault(task.session_id, Conversation())
        run = TaskRun(
            task,
            models=self._models,
            tools=self._tools,
            conversation=conversation,
            publish=self._bus.publish,
            trusted_workspace=trusted,
            user_directory=self._user_directory,
        )
        self._runs[task.id] = run
        run.begin(command.request_id)
        handle = asyncio.create_task(run.execute(), name=f"derrick-{task.id}")
        self._handles[task.id] = handle
        # A callback, so that a task always gets a final event, even if it is cancelled
        # before its first step.
        handle.add_done_callback(partial(self._finish, run))

    def _finish(self, run: TaskRun, handle: asyncio.Task[str]) -> None:
        del self._runs[run.task.id], self._handles[run.task.id]
        if handle.cancelled():
            run.end_cancelled()
            return
        match handle.exception():
            case None:
                run.end_completed(handle.result())
            case TaskStoppedError() as error:
                run.end_failed(error.reason, str(error))
            case ProviderError() as error:
                run.end_failed(FailureReason.PROVIDER_ERROR, str(error))
            case InstructionError() as error:
                run.end_failed(FailureReason.INSTRUCTIONS, str(error))
            case error:
                logger.error("Task %s failed unexpectedly", run.task.id, exc_info=error)
                # The exception's own message might contain anything, so isn't shown.
                run.end_failed(
                    FailureReason.INTERNAL_ERROR, f"internal error: {type(error).__name__}"
                )
