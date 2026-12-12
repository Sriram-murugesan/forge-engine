"""Putting files back as they were before an operation."""

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from derrick_engine.checkpoints import (
    Change,
    ChangeStatus,
    Checkpoint,
    CheckpointError,
    Checkpoints,
    CheckpointStatus,
    DamagedError,
    identify_file,
)
from derrick_engine.config import PermissionRule
from derrick_engine.contracts import (
    ExecutionResult,
    ExecutionStatus,
    Permission,
    TaskOrigin,
)
from derrick_engine.permissions import DecidedBy, PermissionManager
from derrick_engine.sandbox import Entry, Tree, Workspace, WorkspaceError
from derrick_engine.storage import AuditDecision, AuditEntry, AuditLog

logger = logging.getLogger(__name__)

_MAX_AUDITED = 50
_CHANGED = "it has changed since"


class UndoError(Exception):
    """Nothing was undone. The message is safe to show."""


class UndoAction(StrEnum):
    RESTORE = "restore"
    """Put back what it was before."""
    BRING_BACK = "bring back"
    """Create it again."""
    REMOVE = "remove"


@dataclass(frozen=True)
class UndoFile:
    path: str
    action: UndoAction
    conflict: bool
    """It has changed since the operation, so undoing would lose that too."""
    change: Change
    now: Entry | None
    """What was there when the user was shown this."""


@dataclass(frozen=True)
class UndoPlan:
    """What undoing would do, to show the user first."""

    checkpoint: Checkpoint
    files: tuple[UndoFile, ...]

    @property
    def tool(self) -> str:
        return self.checkpoint.tool

    @property
    def subject(self) -> str:
        """Such as the command that ran."""
        return self.checkpoint.subject

    @property
    def created_at(self) -> datetime:
        return self.checkpoint.created_at

    @property
    def session_id(self) -> str:
        return self.checkpoint.session_id

    @property
    def interrupted(self) -> bool:
        """It never finished, so changes by others can't be told apart from its own."""
        return self.checkpoint.status is CheckpointStatus.OPEN

    @property
    def conflicts(self) -> tuple[UndoFile, ...]:
        return tuple(file for file in self.files if file.conflict)


@dataclass
class UndoResult:
    done: list[str] = field(default_factory=list)
    kept: list[tuple[str, str]] = field(default_factory=list)
    """Paths left as they are, and why."""
    failed: list[tuple[str, str]] = field(default_factory=list)
    """Paths that couldn't be changed, and why. Undoing again tries them again."""


class Undo:
    """Only the user may undo. It isn't a tool, so a model can't ask for it."""

    def __init__(
        self,
        *,
        checkpoints: Checkpoints,
        permissions: PermissionManager,
        audit: AuditLog,
        origin: TaskOrigin,
    ) -> None:
        self._checkpoints = checkpoints
        self._permissions = permissions
        self._audit = audit
        self._origin = origin

    async def preview(self, directory: Path) -> UndoPlan | None:
        """The latest operation in a workspace that can be undone. Changes nothing.

        Raises `UndoError`.
        """
        try:
            workspace = await asyncio.to_thread(self._open, directory)
            async with self._checkpoints.lock(workspace):
                for checkpoint in await self._checkpoints.undoable(workspace):
                    changes = await self._checkpoints.changes(checkpoint, workspace)
                    plan = await asyncio.to_thread(_plan, checkpoint, changes, workspace)
                    if plan.files:
                        return plan
        except (CheckpointError, WorkspaceError) as exc:
            raise UndoError(str(exc)) from None
        except OSError as exc:
            raise UndoError(exc.strerror or type(exc).__name__) from None
        except SQLAlchemyError as exc:
            raise UndoError(f"the database failed: {type(exc).__name__}") from None
        return None

    async def apply(self, plan: UndoPlan, *, overwrite: bool) -> UndoResult:
        """Undo what the user was shown. Once started, this finishes even if cancelled.

        Files that have changed since are left alone, unless the user said to `overwrite`
        them. Raises `UndoError`.
        """
        work = asyncio.create_task(self._apply(plan, overwrite))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            await asyncio.wait([work])
            raise

    async def leave(self, plan: UndoPlan) -> None:
        """Keep the files as they are, so that earlier operations can be undone instead."""
        try:
            await self._record(plan, {}, {file.path for file in plan.files})
        except SQLAlchemyError as exc:
            raise UndoError(f"the database failed: {type(exc).__name__}") from None

    def _open(self, directory: Path) -> Workspace:
        if self._origin is not TaskOrigin.CLI:
            raise UndoError("only the terminal can undo changes to files")
        if self._permissions.permission_rule(Permission.FILESYSTEM_WRITE) is PermissionRule.DENY:
            raise UndoError("your settings say that Derrick may not change files")
        return Workspace(directory)

    async def _apply(self, plan: UndoPlan, overwrite: bool) -> UndoResult:
        start = monotonic()
        try:
            workspace = await asyncio.to_thread(self._open, plan.checkpoint.workspace)
        except WorkspaceError as exc:
            raise UndoError(str(exc)) from None
        try:
            async with self._checkpoints.lock(workspace):
                entry = self._audit_entry(plan, overwrite)
                try:
                    await self._audit.record_decision(entry)
                except Exception as exc:
                    raise UndoError(
                        f"it can't be recorded in the audit log ({type(exc).__name__}), "
                        "so nothing was changed"
                    ) from exc
                result = await asyncio.to_thread(self._restore, plan, workspace, overwrite)
                problems = len(result.failed)
                outcome = ExecutionResult(
                    call_id=plan.checkpoint.id,
                    tool_name="undo",
                    status=ExecutionStatus.ERROR if problems else ExecutionStatus.SUCCESS,
                    error=f"{problems} of {len(plan.files)} files failed" if problems else None,
                    duration_seconds=monotonic() - start,
                )
                try:
                    await self._record(plan, dict(result.failed), {path for path, _ in result.kept})
                    await self._audit.record_result(entry.id, outcome)
                except Exception:
                    # Undoing again would find nothing left to do, so this does no harm.
                    logger.exception("Could not record an undo")
            return result
        except CheckpointError as exc:
            raise UndoError(str(exc)) from None

    def _audit_entry(self, plan: UndoPlan, overwrite: bool) -> AuditEntry:
        checkpoint = plan.checkpoint
        details = {
            "checkpoint": checkpoint.id,
            "operation": checkpoint.operation_id,
            "overwrite": overwrite,
            "files": len(plan.files),
            "paths": [file.path for file in plan.files[:_MAX_AUDITED]],
        }
        return AuditEntry(
            task_id=checkpoint.task_id,
            session_id=checkpoint.session_id,
            origin=self._origin.value,
            tool="undo",
            arguments=json.dumps(details),
            decision=AuditDecision.ALLOWED,
            decided_by=DecidedBy.USER.value,
        )

    async def _record(self, plan: UndoPlan, failed: dict[str, str], kept: set[str]) -> None:
        changes = [
            file.change.model_copy(
                update={"status": ChangeStatus.KEPT if file.path in kept else ChangeStatus.RESTORED}
            )
            for file in plan.files
            if file.path not in failed
        ]
        status = CheckpointStatus.UNDONE
        if failed:
            # If it was interrupted, it stays so: what's left still isn't known to be its own.
            status = plan.checkpoint.status
        await self._checkpoints.update(plan.checkpoint, status, changes)

    def _restore(self, plan: UndoPlan, workspace: Workspace, overwrite: bool) -> UndoResult:
        return _Restoration(plan, workspace, self._checkpoints, overwrite).run()


def _plan(checkpoint: Checkpoint, changes: list[Change], workspace: Workspace) -> UndoPlan:
    tree = Tree(workspace)
    files: list[UndoFile] = []
    for change in changes:
        if change.status is not ChangeStatus.PENDING:
            continue
        try:
            now = tree.state(change.path, identify_file)
        except PermissionError:
            now = change.after  # checked again after making its directory readable
        if now == change.before:
            continue
        if change.before is None:
            action = UndoAction.REMOVE
        else:
            action = UndoAction.BRING_BACK if now is None else UndoAction.RESTORE
        conflict = checkpoint.status is CheckpointStatus.OPEN or now != change.after
        files.append(UndoFile(change.path, action, conflict, change, now))
    return UndoPlan(checkpoint, tuple(files))


class _Restoration:
    """Changes one file at a time, in an order that works, and carries on after failures."""

    def __init__(
        self, plan: UndoPlan, workspace: Workspace, checkpoints: Checkpoints, overwrite: bool
    ) -> None:
        self._plan = plan
        self._tree = Tree(workspace)
        self._contents = checkpoints.contents
        self._result = UndoResult()
        self._settled: set[str] = set()
        self._opened: dict[str, Entry] = {}
        """Directories whose permissions had to change first."""
        self._overwrite = overwrite

    def run(self) -> UndoResult:
        files: list[UndoFile] = []
        for file in self._plan.files:
            if file.conflict and not self._overwrite:
                self._keep(file, _CHANGED)
            else:
                files.append(file)
        outside_in = sorted(files, key=lambda file: file.path.count("/"))
        inside_out = outside_in[::-1]

        for file in outside_in:
            self._try(file, self._open_directory)
        for file in inside_out:
            self._try(file, self._clear)
        for file in outside_in:
            self._try(file, self._make_directory)
        for file in outside_in:
            self._try(file, self._put)
        for file in inside_out:
            self._try(file, self._finish)
        return self._result

    def _try(self, file: UndoFile, step: Callable[[UndoFile], None]) -> None:
        if file.path in self._settled:
            return
        try:
            step(file)
        except (DamagedError, WorkspaceError) as exc:
            self._fail(file, str(exc))
        except OSError as exc:
            self._fail(file, exc.strerror or type(exc).__name__)

    def _open_directory(self, file: UndoFile) -> None:
        """Make sure a directory's files can be reached."""
        now = file.now
        if now is None or now.kind != "directory" or now.mode & 0o700 == 0o700:
            return
        if self._unchanged(file, now):
            opened = now.model_copy(update={"mode": now.mode | 0o700})
            self._tree.set_directory_mode(file.path, opened.mode)
            self._opened[file.path] = opened

    def _clear(self, file: UndoFile) -> None:
        """Remove what shouldn't be there."""
        before, now = file.change.before, file.now
        # A file or link replacing another does so in one step instead, in `_put`.
        replaced = before is not None and _is(before, "directory") == _is(now, "directory")
        if now is None or replaced or not self._unchanged(file, self._opened.get(file.path, now)):
            return
        try:
            self._tree.remove(file.path)
        except OSError:
            if not _is(now, "directory"):
                raise
            self._keep(file, "it has other files in it")
            return
        if before is None:
            self._done(file)

    def _make_directory(self, file: UndoFile) -> None:
        before = file.change.before
        if _is(before, "directory") and not _is(file.now, "directory"):
            if file.now is None and not self._unchanged(file, file.now):
                return
            self._tree.make_directory(file.path)

    def _put(self, file: UndoFile) -> None:
        before, now = file.change.before, file.now
        if before is None or before.kind == "directory":
            return
        # If a directory was in the way, `_clear` has removed it.
        expected = None if _is(now, "directory") else now
        if not self._unchanged(file, expected):
            return
        if before.kind == "link":
            self._tree.put_link(file.path, before.content)
        else:
            self._tree.put_file(
                file.path, before.mode, lambda to: self._contents.copy(before.content, to)
            )
        self._done(file)

    def _finish(self, file: UndoFile) -> None:
        before = file.change.before
        if before is not None and before.kind == "directory":
            self._tree.set_directory_mode(file.path, before.mode)
            self._done(file)

    def _unchanged(self, file: UndoFile, expected: Entry | None) -> bool:
        """Whether a file is still what the user was shown. If not, it's left alone."""
        now = self._tree.state(file.path, identify_file)
        if now == expected:
            return True
        if now == file.change.before:
            self._done(file)
        else:
            self._keep(file, _CHANGED)
        return False

    def _done(self, file: UndoFile) -> None:
        self._settled.add(file.path)
        self._result.done.append(file.path)

    def _keep(self, file: UndoFile, why: str) -> None:
        self._settled.add(file.path)
        self._result.kept.append((file.path, why))

    def _fail(self, file: UndoFile, why: str) -> None:
        self._settled.add(file.path)
        self._result.failed.append((file.path, why))


def _is(entry: Entry | None, kind: str) -> bool:
    return entry is not None and entry.kind == kind
