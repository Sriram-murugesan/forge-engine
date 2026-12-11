"""Runs commands in isolation, using bubblewrap."""

import asyncio
import codecs
import logging
import os
import shutil
from asyncio.subprocess import DEVNULL, PIPE, STDOUT, Process
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

from derrick_engine.sandbox.limits import Limits
from derrick_engine.sandbox.programs import Programs, find_programs
from derrick_engine.sandbox.secrets import is_secret_directory, is_secret_file
from derrick_engine.sandbox.tree import Identity
from derrick_engine.sandbox.workspace import (
    PROTECTED_NAMES,
    PROTECTED_PATHS,
    Workspace,
    WorkspaceError,
)

logger = logging.getLogger(__name__)

# Fixed, so that a program planted in the user's PATH can't take bubblewrap's place.
_TRUSTED_PATH = "/usr/bin:/bin:/usr/local/bin"
_SYSTEM_LINKS = ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
# What programs need to start, find each other, and look up the user's name.
_SYSTEM_FILES = (
    "/etc/alternatives",
    "/etc/group",
    "/etc/ld.so.cache",
    "/etc/ld.so.conf",
    "/etc/ld.so.conf.d",
    "/etc/localtime",
    "/etc/nsswitch.conf",
    "/etc/passwd",
)
_PATH = "/usr/local/bin:/usr/bin:/bin"
_CHECK_TIMEOUT = 10
_DISK_CHECK_SECONDS = 0.5
_MAX_HIDDEN = 1000
_MAX_KEY_BYTES = 1_000_000


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    output: str
    """Standard output and standard error, in the order they were written."""
    truncated: bool
    problem: str | None = None
    """Why it failed, if Derrick's limits may be the reason."""


class Sandbox:
    """Commands can change the workspace, and read the system's programs.

    They have no network, and cannot see the user's other files, environment variables
    or processes. Files that hold secrets look empty. Memory, CPU, processes and disk
    use are limited.
    """

    def __init__(
        self, bubblewrap: str, limits: Limits | None = None, programs: Programs | None = None
    ) -> None:
        self._bubblewrap = bubblewrap
        self.limits = limits or Limits.detect(None)
        self._programs = programs or Programs()

    @classmethod
    async def detect(cls, programs: Iterable[Path] = ()) -> Self | None:
        """Return a sandbox, or None if one doesn't work on this machine.

        Bubblewrap can be installed but blocked by the system, so this tries it.
        `programs` are directories of extra programs that commands may use.
        """
        path = shutil.which("bwrap", path=_TRUSTED_PATH)
        if path is None:
            return None
        found = await asyncio.to_thread(find_programs, programs)
        # The strongest limits come from systemd, but not every system has it.
        for limits in Limits.options(shutil.which("systemd-run", path=_TRUSTED_PATH)):
            sandbox = cls(path, limits, found)
            if await sandbox._works():
                if not limits.whole_command:
                    logger.warning("Only each process's memory is limited, not their total")
                return sandbox
        return None

    async def _works(self) -> bool:
        with TemporaryDirectory(prefix="derrick-") as directory:
            try:
                async with asyncio.timeout(_CHECK_TIMEOUT):
                    result = await self.run("echo works", Workspace(Path(directory)))
            except (OSError, TimeoutError):
                return False
        if result.output.strip() != "works":
            logger.info("The sandbox does not work: %s", result.output.strip()[:200])
            return False
        return True

    async def run(
        self,
        command: str,
        workspace: Workspace,
        *,
        writable: bool = True,
        max_output: int = 20_000,
        on_output: Callable[[str], None] = lambda text: None,
    ) -> CommandResult:
        """Run a shell command. If cancelled, kills it and everything it started.

        Unless `writable`, it can only read the workspace.
        """
        found = await asyncio.to_thread(_scan, workspace.root)
        with _empty() as empty:
            return await self._run(
                [*self._arguments(workspace, found, empty, writable), "/bin/sh", "-c", command],
                workspace.root,
                _Output(max_output, on_output),
            )

    async def _run(
        self, arguments: Sequence[str], directory: Path, output: "_Output"
    ) -> CommandResult:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            stdin=DEVNULL,
            stdout=PIPE,
            stderr=STDOUT,
            env=self.limits.environment,  # for systemd-run; the command gets none of it
            start_new_session=True,
        )
        assert process.stdout is not None  # noqa: S101 - because of PIPE
        disk = asyncio.create_task(self._stop_if_disk_fills(process, directory))
        try:
            while chunk := await process.stdout.read(8192):
                output.add(chunk)
            exit_code = await process.wait()
        finally:
            disk.cancel()
            if process.returncode is None:
                # Bubblewrap is the first process in its own process namespace, so when
                # it dies the kernel kills everything inside.
                process.kill()
                await process.wait()
        text, truncated = output.finish()
        if disk.done() and not disk.cancelled() and disk.result():
            problem: str | None = "stopped because the disk was nearly full"
        else:
            problem = self.limits.explain(exit_code)
        return CommandResult(exit_code, text, truncated, problem)

    async def _stop_if_disk_fills(self, process: Process, directory: Path) -> bool:
        try:
            floor = self.limits.disk_floor(shutil.disk_usage(directory).free)
            while True:
                await asyncio.sleep(_DISK_CHECK_SECONDS)
                if shutil.disk_usage(directory).free < floor:
                    break
        except OSError:  # the directory is gone
            return False
        if process.returncode is None:
            process.kill()
        return True

    def _arguments(
        self, workspace: Workspace, found: "_Found", empty: Path, writable: bool
    ) -> list[str]:
        root = str(workspace.root)
        search_path = ":".join([*map(str, self._programs.searched), _PATH])
        arguments = [
            *self.limits.outer,
            self._bubblewrap,
            # New namespaces: no network, and no sight of other processes.
            "--unshare-all",
            "--unshare-user",
            "--disable-userns",
            "--die-with-parent",
            "--new-session",  # no access to the user's terminal
            *("--cap-drop", "ALL"),
            *("--hostname", "sandbox"),
            "--clearenv",
            *("--setenv", "PATH", search_path),
            *("--setenv", "HOME", "/tmp"),  # noqa: S108 - the sandbox's own
            *("--setenv", "LANG", "C.UTF-8"),
            *("--setenv", "TERM", "dumb"),
            *("--setenv", "UV_OFFLINE", "1"),  # fail at once, instead of after retrying
            # The file system starts out empty.
            *("--ro-bind", "/usr", "/usr"),
            *("--proc", "/proc"),
            *("--dev", "/dev"),
            *("--size", str(self.limits.temporary_bytes), "--tmpfs", "/tmp"),  # noqa: S108
        ]
        for link in map(Path, _SYSTEM_LINKS):
            if link.is_symlink():
                arguments += ["--symlink", str(link.readlink()), str(link)]
            elif link.is_dir():
                arguments += ["--ro-bind", str(link), str(link)]
        for system_file in _SYSTEM_FILES:
            arguments += ["--ro-bind-try", system_file, system_file]
        for program in self._programs.shared:
            arguments += ["--ro-bind-try", str(program), str(program)]
        arguments += ["--bind" if writable else "--ro-bind", root, root]
        for protected in found.protected:
            arguments += ["--ro-bind", str(protected), str(protected)]
        # A mount stays with its file, so renaming a parent directory uncovers nothing.
        for file in found.secret_files:
            arguments += ["--ro-bind", str(empty / "file"), str(file)]
        for hidden in found.secret_directories:
            arguments += ["--ro-bind", str(empty / "directory"), str(hidden)]
        return [*arguments, "--remount-ro", "/", "--chdir", root, "--", *self.limits.inner]


@dataclass(frozen=True)
class _Found:
    """What needs special treatment in a workspace."""

    protected: Sequence[Path]
    secret_files: Sequence[Path]
    secret_directories: Sequence[Path]


def _scan(root: Path) -> _Found:
    """Search the whole workspace.

    No directory is skipped, because a command could move a secret into it.
    """
    # Each is mounted whole. Something inside a directory can't be protected alone,
    # because the directory could be renamed and replaced.
    protected = [path for name in PROTECTED_PATHS if _is_real(path := root / name)]
    files: set[Path] = set()
    directories: set[Path] = set()

    for parent, subdirectories, names in os.walk(root):
        here = Path(parent)
        for name in PROTECTED_NAMES.intersection([*subdirectories, *names]):
            if _is_real(path := here / name):
                protected.append(path)
        for name in (*subdirectories, *names):
            if is_secret_file(name) or is_secret_directory(name):
                # Links are followed, to hide what they lead to.
                path = (here / name).resolve()
                if path == root or not path.is_relative_to(root):
                    continue  # outside, so not visible anyway
                if path.is_file() and is_secret_file(name):
                    files.add(path)
                elif path.is_dir() and is_secret_directory(name):
                    directories.add(path)
            elif name.lower().endswith((".pem", ".key")) and _is_private_key(here / name):
                files.add(here / name)
        # Not searched further: already protected, or hidden.
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in PROTECTED_NAMES and here / name not in directories
        ]
    files = {file for file in files if not directories.intersection(file.parents)}
    if len(files) + len(directories) + len(protected) > _MAX_HIDDEN:
        raise WorkspaceError("the workspace has too many files that hold secrets to hide them all")
    return _Found(protected, sorted(files), sorted(directories))


def find_hidden(workspace: Workspace) -> frozenset[Identity]:
    """What commands can't change: secrets, and what could run outside the sandbox.

    Identified by device and inode, so that they're recognized if a directory is renamed.
    """
    found = _scan(workspace.root)
    hidden: set[Identity] = set()
    for path in (*found.protected, *found.secret_files, *found.secret_directories):
        with suppress(FileNotFoundError):
            info = path.lstat()
            hidden.add((info.st_dev, info.st_ino))
    return frozenset(hidden)


def _is_real(path: Path) -> bool:
    return path.exists() and not path.is_symlink()


def _is_private_key(path: Path) -> bool:
    """Tell private keys from certificates, which are public and often needed."""
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as file:
            data = file.read(_MAX_KEY_BYTES + 1)
    except OSError:  # then the sandbox can't read it either
        return False
    return b"PRIVATE KEY" in data or len(data) > _MAX_KEY_BYTES


@contextmanager
def _empty() -> Iterator[Path]:
    """Make an empty file and directory, to put in place of secrets."""
    with TemporaryDirectory(prefix="derrick-") as name:
        path = Path(name)
        (path / "file").touch()
        (path / "directory").mkdir()
        yield path


class _Output:
    """Collects output, keeping the start and end if there is too much."""

    def __init__(self, limit: int, on_output: Callable[[str], None]) -> None:
        self._half = limit // 2
        self._on_output = on_output
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._start = ""
        self._end: deque[str] = deque(maxlen=self._half)
        self._total = 0

    def add(self, data: bytes, *, final: bool = False) -> None:
        text = self._decoder.decode(data, final)
        room = self._half - len(self._start)
        if shown := text[:room]:
            self._on_output(shown)
        self._start += shown
        self._end.extend(text[room:])
        self._total += len(text)

    def finish(self) -> tuple[str, bool]:
        self.add(b"", final=True)
        end = "".join(self._end)
        missing = self._total - len(self._start) - len(end)
        if missing:
            return f"{self._start}\n[… {missing} characters removed …]\n{end}", True
        return self._start + end, False
