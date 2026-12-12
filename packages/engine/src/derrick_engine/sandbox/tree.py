"""Exact access to a workspace's files, for saving and restoring them.

Unlike `Workspace`, this never follows a link, even to somewhere else in the workspace.
"""

import errno
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO, Literal
from uuid import uuid4

from derrick_engine.contracts import Contract
from derrick_engine.sandbox.errors import WorkspaceError
from derrick_engine.sandbox.scan import PROTECTED_NAMES, PROTECTED_PATHS, Identity
from derrick_engine.sandbox.secrets import is_secret_path
from derrick_engine.sandbox.workspace import Workspace

type Read = Callable[[str, os.stat_result, BinaryIO], str]
"""Takes an open file's path and details, and returns what identifies its contents."""


class Entry(Contract):
    """What is at a path."""

    kind: Literal["file", "directory", "link"]
    mode: int = 0
    """Permissions. Always 0 for links, which have none."""
    content: str = ""
    """What identifies a file's contents, or where a link leads."""


class Tree:
    """The methods block, and raise `OSError` as well as `WorkspaceError`."""

    def __init__(self, workspace: Workspace) -> None:
        self._workspace = workspace

    def scan(
        self, read: Read, *, hidden: frozenset[Identity] = frozenset(), strict: bool
    ) -> dict[str, Entry]:
        """Everything in the workspace, by path, except `hidden`.

        If `strict`, anything that can't be recorded faithfully is an error. Otherwise it's
        recorded as well as possible.
        """
        found: dict[str, Entry] = {}

        def fail(exc: OSError) -> None:
            if strict:
                raise exc

        with self._workspace._directory(()) as root:
            walk = os.fwalk(".", dir_fd=root, follow_symlinks=False, onerror=fail)
            for here, directories, names, parent in walk:
                deeper: list[str] = []
                for name in (*directories, *names):
                    path = os.path.normpath(f"{here}/{name}")
                    entry = None
                    with suppress(FileNotFoundError):  # deleted while looking
                        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                        if (info.st_dev, info.st_ino) not in hidden:
                            entry = _entry(parent, name, path, read, strict=strict)
                    if entry is not None:
                        found[path] = entry
                        if entry.kind == "directory":
                            deeper.append(name)
                directories[:] = deeper
        return found

    def state(self, path: str, read: Read, *, strict: bool = False) -> Entry | None:
        """What is at a path, or None if there's nothing."""
        try:
            with self._parent(path) as (parent, name):
                return _entry(parent, name, path, read, strict=strict)
        except OSError as exc:
            # A parent may be missing, or be a file or a link instead.
            if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                return None
            raise

    def put_file(self, path: str, mode: int, write: Callable[[BinaryIO], None]) -> None:
        """Create or replace a file in one step. If `write` fails, nothing changes."""
        with self._changing(path) as (parent, name):
            temporary = _temporary_name()
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
            try:
                with os.fdopen(os.open(temporary, flags, 0o600, dir_fd=parent), "wb") as file:
                    write(file)
                    os.fchmod(file.fileno(), mode)
                os.rename(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
            except BaseException:
                with suppress(FileNotFoundError):
                    os.unlink(temporary, dir_fd=parent)
                raise

    def put_link(self, path: str, target: str) -> None:
        with self._changing(path) as (parent, name):
            temporary = _temporary_name()
            os.symlink(target, temporary, dir_fd=parent)
            try:
                os.rename(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
            except BaseException:
                os.unlink(temporary, dir_fd=parent)
                raise

    def make_directory(self, path: str) -> None:
        with self._changing(path) as (parent, name):
            os.mkdir(name, 0o700, dir_fd=parent)

    def remove(self, path: str) -> None:
        """Remove a file or link, or an empty directory."""
        with self._changing(path) as (parent, name):
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                os.rmdir(name, dir_fd=parent)
            else:
                os.unlink(name, dir_fd=parent)

    def set_directory_mode(self, path: str, mode: int) -> None:
        with self._changing(path) as (parent, name):
            # O_PATH, because the directory may be unreadable, which is what needs fixing.
            flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            directory = os.open(name, flags, dir_fd=parent)
            try:
                Path(f"/proc/self/fd/{directory}").chmod(mode)
            finally:
                os.close(directory)

    @contextmanager
    def _changing(self, path: str) -> Iterator[tuple[int, str]]:
        relative = Path(path)
        protected = any(part.casefold() in PROTECTED_NAMES for part in relative.parts)
        if protected or relative in PROTECTED_PATHS or is_secret_path(relative):
            raise WorkspaceError(f"{path} is protected from changes")
        with self._parent(path) as found:
            yield found

    @contextmanager
    def _parent(self, path: str) -> Iterator[tuple[int, str]]:
        if any(part in ("", ".", "..") for part in path.split("/")) or "\0" in path:
            raise WorkspaceError(f"{path!r} is not a path inside the workspace")
        with self._workspace._parent(Path(path)) as found:
            yield found


def _entry(parent: int, name: str, path: str, read: Read, *, strict: bool) -> Entry | None:
    try:
        path.encode()
    except UnicodeEncodeError:
        if strict:
            raise WorkspaceError("a file's name isn't valid text") from None
        return None
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    mode = stat.S_IMODE(info.st_mode) & 0o777
    if stat.S_ISDIR(info.st_mode):
        return Entry(kind="directory", mode=mode)
    if stat.S_ISLNK(info.st_mode):
        target = os.readlink(name, dir_fd=parent)
        try:
            target.encode()
        except UnicodeEncodeError:
            if strict:
                raise WorkspaceError(f"{path} leads to a name that isn't valid text") from None
            target = "unreadable"
        return Entry(kind="link", content=target)
    if not stat.S_ISREG(info.st_mode):
        if strict:
            raise WorkspaceError(f"{path} is not an ordinary file")
        return Entry(kind="file", mode=mode, content="special")
    try:
        # O_NONBLOCK, in case it has just been replaced with a pipe.
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise WorkspaceError(f"{path} changed while it was being read")
            content = read(path, info, file)
    except PermissionError:
        if strict:
            raise WorkspaceError(f"{path} can't be read") from None
        content = "unreadable"
    return Entry(kind="file", mode=stat.S_IMODE(info.st_mode) & 0o777, content=content)


def _temporary_name() -> str:
    return f".derrick-{uuid4().hex}.tmp"
