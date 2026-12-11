"""Combines Derrick's rules, the user's config, and the user's answers."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from derrick_engine.config import PermissionRule
from derrick_engine.contracts import (
    AgentTask,
    Permission,
    PermissionDecision,
    TaskOrigin,
    ToolDefinition,
)

# After this many refusals, a tool is off for the rest of the task.
MAX_REFUSALS = 3

_FILES = frozenset({Permission.FILESYSTEM_READ, Permission.FILESYSTEM_WRITE})
_NEEDS_WORKSPACE = _FILES | {Permission.PROCESS_EXECUTE, Permission.MEMORY_WRITE}
# Memories are obeyed, so the user must approve the text of each one.
_ALWAYS_ASK = frozenset({Permission.MEMORY_WRITE})
# A web page can influence a browser task, so it must never reach the user's machine.
_NEVER_FOR_BROWSER = _NEEDS_WORKSPACE

type Ask = Callable[[frozenset[Permission]], Awaitable[PermissionDecision]]


class DecidedBy(StrEnum):
    RULE = "rule"
    """Derrick's own rules, or the config."""
    USER = "user"
    EARLIER_ANSWER = "earlier_answer"


@dataclass(frozen=True)
class Authorization:
    allowed: bool
    by: DecidedBy
    reason: str = ""
    """Why not. Shown to the model."""


@dataclass
class _Refusals:
    task_id: str
    calls: set[tuple[str, str]] = field(default_factory=set)
    counts: dict[str, int] = field(default_factory=dict)


class PermissionManager:
    def __init__(self, rules: Mapping[Permission, PermissionRule]) -> None:
        self._rules = rules
        self._grants: set[tuple[str, str, frozenset[Permission]]] = set()
        self._refusals: dict[str, _Refusals] = {}  # by session, for its latest task

    def rule(self, task: AgentTask, tool: ToolDefinition) -> PermissionRule:
        """What to do before the user is asked. The strictest rule wins."""
        needed = tool.permissions
        if task.origin is TaskOrigin.BROWSER and needed & _NEVER_FOR_BROWSER:
            return PermissionRule.DENY
        if task.workspace is None and needed & _NEEDS_WORKSPACE:
            return PermissionRule.DENY
        return self.configured_rule(tool)

    def configured_rule(self, tool: ToolDefinition) -> PermissionRule:
        """What the user's config says, leaving aside any particular task."""
        rules = {self._rules.get(permission, PermissionRule.ASK) for permission in tool.permissions}
        for rule in (PermissionRule.DENY, PermissionRule.ASK):
            if rule in rules:
                return rule
        return PermissionRule.ASK if tool.permissions & _ALWAYS_ASK else PermissionRule.ALLOW

    async def authorize(
        self, task: AgentTask, tool: ToolDefinition, arguments: str, ask: Ask
    ) -> Authorization:
        """Decide about one call, asking the user if necessary.

        `arguments` identifies the call, so must be the same for equal arguments.
        """
        match self.rule(task, tool):
            case PermissionRule.ALLOW:
                return Authorization(True, DecidedBy.RULE)
            case PermissionRule.DENY:
                return Authorization(
                    False, DecidedBy.RULE, f"this task is not allowed to use {tool.name}"
                )

        grant = (task.session_id, tool.name, tool.permissions)
        if grant in self._grants:
            return Authorization(True, DecidedBy.EARLIER_ANSWER)

        refusals = self._refusals.get(task.session_id)
        if refusals is None or refusals.task_id != task.id:
            refusals = self._refusals[task.session_id] = _Refusals(task.id)
        if (tool.name, arguments) in refusals.calls:
            return Authorization(
                False, DecidedBy.EARLIER_ANSWER, "the user already refused this. Do not repeat it"
            )
        if refusals.counts.get(tool.name, 0) >= MAX_REFUSALS:
            return Authorization(
                False,
                DecidedBy.EARLIER_ANSWER,
                f"the user keeps refusing {tool.name}. Do not use it again",
            )

        decision = await ask(tool.permissions)
        if decision is PermissionDecision.DENY:
            refusals.calls.add((tool.name, arguments))
            refusals.counts[tool.name] = refusals.counts.get(tool.name, 0) + 1
            return Authorization(False, DecidedBy.USER, "the user refused permission")
        if decision is PermissionDecision.ALLOW_FOR_SESSION and not tool.permissions & _ALWAYS_ASK:
            self._grants.add(grant)
        return Authorization(True, DecidedBy.USER)
