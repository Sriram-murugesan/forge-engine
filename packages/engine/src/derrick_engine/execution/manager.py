"""The only path from a model's request to a running tool."""

import asyncio
import json
import logging
from collections.abc import Sequence
from time import monotonic
from typing import Any

from pydantic import ValidationError

from derrick_engine.config import PermissionRule
from derrick_engine.contracts import (
    AgentTask,
    ExecutionResult,
    ExecutionStatus,
    InvalidToolArgumentsError,
    ToolCall,
    ToolCallContext,
    ToolDefinition,
)
from derrick_engine.memory import MemoryStore
from derrick_engine.permissions import DecidedBy, PermissionManager
from derrick_engine.sandbox import Sandbox, Workspace, WorkspaceError, remove_secrets
from derrick_engine.storage import AuditDecision, AuditEntry, AuditLog
from derrick_engine.tools import (
    EditFile,
    FindFiles,
    Git,
    ListFiles,
    ReadFile,
    Remember,
    RunCommand,
    SearchFiles,
    Tool,
    ToolContext,
    ToolError,
    ToolOutput,
    ToolRegistry,
    WriteFile,
)

logger = logging.getLogger(__name__)


def create_tools(sandbox: Sandbox | None, memory: MemoryStore | None = None) -> ToolRegistry:
    """The built-in tools. Without a sandbox, none that run programs."""
    registry = ToolRegistry([ListFiles(), FindFiles(), ReadFile(), EditFile(), WriteFile()])
    if sandbox is not None:
        for tool in (SearchFiles(sandbox), Git(sandbox), RunCommand(sandbox)):
            registry.register(tool)
    if memory is not None:
        registry.register(Remember(memory))
    return registry


class ExecutionManager:
    """Implements `ToolExecutor`.

    For each call: find the tool, check the arguments, get permission, record the
    decision, and only then run it. If the decision can't be recorded, it doesn't run.
    """

    def __init__(
        self, *, registry: ToolRegistry, permissions: PermissionManager, audit: AuditLog
    ) -> None:
        self._registry = registry
        self._permissions = permissions
        self._audit = audit

    def definitions(self, task: AgentTask) -> Sequence[ToolDefinition]:
        return tuple(
            definition
            for tool in self._registry.all
            if self._permissions.rule(task, definition := tool.definition)
            is not PermissionRule.DENY
        )

    async def execute(self, call: ToolCall, context: ToolCallContext) -> ExecutionResult:
        start = monotonic()

        def result(
            status: ExecutionStatus, output: ToolOutput | None = None, error: str | None = None
        ) -> ExecutionResult:
            return ExecutionResult(
                call_id=call.id,
                tool_name=call.name,
                status=status,
                output=remove_secrets(output.text) if output else "",
                truncated=output.truncated if output else False,
                error=error,
                duration_seconds=monotonic() - start,
            )

        task = context.task
        tool = self._registry.get(call.name)
        if tool is None:
            names = ", ".join(d.name for d in self.definitions(task)) or "none"
            missing = f"there is no tool called {call.name!r}. Available: {names}"
            await self._record(task, call, AuditDecision.INVALID, DecidedBy.RULE, missing)
            return result(ExecutionStatus.ERROR, error=missing)
        error: str | None = None
        try:
            values = call.parse_arguments()
            arguments = tool.arguments_type.model_validate(values)
            workspace = await _open(task)
        except InvalidToolArgumentsError as exc:
            error = str(exc)
        except ValidationError as exc:
            error = f"invalid arguments: {_explain(exc)}"
        except WorkspaceError as exc:
            error = f"the workspace cannot be used: {exc}"
        if error is not None:
            await self._record(task, call, AuditDecision.INVALID, DecidedBy.RULE, error)
            return result(ExecutionStatus.ERROR, error=error)

        definition = tool.definition
        answer = await self._permissions.authorize(
            task, definition, json.dumps(values, sort_keys=True), context.request_permission
        )
        decision = AuditDecision.ALLOWED if answer.allowed else AuditDecision.DENIED
        entry_id = await self._record(task, call, decision, answer.by, answer.reason or None)
        if not answer.allowed:
            return result(ExecutionStatus.DENIED, error=answer.reason)

        context.started()
        try:
            outcome = result(
                **await self._run(
                    tool,
                    arguments,
                    ToolContext(workspace, lambda text: context.progress(remove_secrets(text))),
                    definition,
                )
            )
        except asyncio.CancelledError:
            outcome = result(ExecutionStatus.CANCELLED, error="the task was stopped")
            await self._audit.record_result(entry_id, outcome)
            raise
        await self._audit.record_result(entry_id, outcome)
        return outcome

    async def _run(
        self, tool: Tool[Any], arguments: Any, context: ToolContext, definition: ToolDefinition
    ) -> dict[str, Any]:
        seconds = definition.timeout_seconds
        try:
            async with asyncio.timeout(seconds) as deadline:
                output = await tool.run(arguments, context)
        except ToolError as exc:
            return {"status": ExecutionStatus.ERROR, "error": str(exc) or "failed"}
        except Exception as exc:
            if isinstance(exc, TimeoutError) and deadline.expired():
                return {
                    "status": ExecutionStatus.TIMED_OUT,
                    "error": f"stopped after {seconds:g} seconds",
                }
            logger.exception("Tool %s failed unexpectedly", definition.name)
            # The exception's own message might contain anything, so isn't shown.
            error = f"internal error: {type(exc).__name__}"
            return {"status": ExecutionStatus.ERROR, "error": error}
        status = ExecutionStatus.ERROR if output.error else ExecutionStatus.SUCCESS
        return {"status": status, "output": output, "error": output.error}

    async def _record(
        self,
        task: AgentTask,
        call: ToolCall,
        decision: AuditDecision,
        by: DecidedBy,
        error: str | None,
    ) -> str:
        entry = AuditEntry(
            task_id=task.id,
            session_id=task.session_id,
            origin=task.origin.value,
            tool=call.name,
            arguments=call.arguments_json,
            decision=decision,
            decided_by=by.value,
            error=error,
        )
        await self._audit.record_decision(entry)
        return entry.id


async def _open(task: AgentTask) -> Workspace | None:
    return await asyncio.to_thread(Workspace, task.workspace) if task.workspace else None


def _explain(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, error['loc'])) or 'arguments'}: {error['msg']}"
        for error in exc.errors(include_url=False, include_input=False)
    )
