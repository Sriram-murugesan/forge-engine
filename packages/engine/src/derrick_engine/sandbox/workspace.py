"""File access that cannot leave a directory."""

import fnmatch
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from derrick_engine.config import config_dir
from derrick_engine.sandbox.errors import WorkspaceError
from derrick_engine.sandbox.scan import PROTECTED_NAMES, PROTECTED_PATHS, scan
from derrick_engine.sandbox.secrets import (
    holds_private_key,
    is_secret_file,
    is_secret_path,
    is_sensitive_path,
)
from derrick_engine.storage import data_dir

# Full of files that nobody wrote, so not worth searching.
UNINTERESTING = frozenset({".git", ".mypy_cache", ".venv", "__pycache__", "node_modules", "venv"})

_SYSTEM_DIRECTORIES = ("/bin", "/boot", "/dev", "/etc", "/lib", "/proc", "/run", "/sys", "/usr")


class Workspace:
    """A directory that tools may work in.

    Paths are resolved, checked, then opened one component at a time without following
    links. A link swapped in after the check is therefore an error, not an escape.

    The methods block, so call them from a thread.
    """

    def __init__(self, directory: Path) -> None:
        try:
            self.root = directory.resolve(strict=True)
        except (OSError, RuntimeError):
            raise WorkspaceError(f"{directory} does not exist") from None
        if not self.root.is_dir():
            raise WorkspaceError(f"{directory} is not a directory")
        # These would expose API keys, the audit log, or everything the user has.
        private = [config_dir().resolve(), data_dir().resolve()]
        contains = any(p.is_relative_to(self.root) for p in (*private, Path.home().resolve()))
        if contains or any(self.root.is_relative_to(p) for p in private):
            raise WorkspaceError(f"{directory} is too broad or private to be a workspace")
        if any(self.root.is_relative_to(system) for system in _SYSTEM_DIRECTORIES):
            raise WorkspaceError(f"{directory} is a system directory")

    def read(self, path: str, max_bytes: int) -> bytes:
        """Read a file that is no larger than `max_bytes`."""
        relative = self._locate(path)
        _check_not_secret(path, relative)
        with self._errors(path), self._parent(relative) as (parent, name):
            # O_NONBLOCK, because opening a pipe would otherwise wait forever.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise WorkspaceError(f"{path} is not a file")
                data = file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise WorkspaceError(f"{path} is larger than {max_bytes:,} bytes")
        # Another name for a file that holds secrets, or a key in a file with an ordinary name.
        if holds_private_key(data) or (
            info.st_nlink > 1 and (info.st_dev, info.st_ino) in scan(self.root).secret_identities
        ):
            raise WorkspaceError(f"{path} holds secrets, so only the user can open it")
        return data

    def is_sensitive(self, path: str) -> bool:
        """Whether a file may hold secrets, so needs permission to read. False if unusable."""
        try:
            relative = self._locate(path)
        except WorkspaceError:
            return False  # reading it will fail anyway
        return is_sensitive_path(relative) or is_sensitive_path(Path(path))

    def write(self, path: str, data: bytes) -> None:
        """Create or replace a file, and any directories it needs.

        The file is replaced in one step, so it is never left half-written.
        """
        relative = self.check_writable(path)
        with self._errors(path), self._parent(relative, create=True) as (parent, name):
            mode = 0o666  # less the user's umask
            existing = None
            with suppress(FileNotFoundError):
                existing = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if existing is not None and not stat.S_ISREG(existing.st_mode):
                raise WorkspaceError(f"{path} is not a file")

            temporary = f".derrick-{uuid4().hex}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
            try:
                with os.fdopen(os.open(temporary, flags, mode, dir_fd=parent), "wb") as file:
                    if existing is not None:
                        os.fchmod(file.fileno(), stat.S_IMODE(existing.st_mode))
                    file.write(data)
                os.rename(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
            except BaseException:
                with suppress(FileNotFoundError):
                    os.unlink(temporary, dir_fd=parent)
                raise

    def check_writable(self, path: str) -> Path:
        """Return the real path of a file that may be changed, relative to the workspace."""
        relative = self._locate(path)
        _check_not_secret(path, relative)
        protected = PROTECTED_NAMES.intersection(part.casefold() for part in relative.parts)
        if protected or relative in PROTECTED_PATHS:
            raise WorkspaceError(f"{path} is protected from changes")
        return relative

    def find(self, pattern: str, limit: int) -> list[str]:
        """Find files whose name or path matches a pattern such as *.py or src/**/test_*."""
        pattern = pattern.removeprefix("./")
        # "**/" may match nothing, and here "*" already crosses directories.
        matches = re.compile(fnmatch.translate(re.sub(r"\*\*/", "*", pattern)), re.IGNORECASE).match
        found: list[str] = []
        for parent, directories, names in os.walk(self.root):
            directories[:] = sorted(set(directories) - UNINTERESTING)
            here = Path(parent).relative_to(self.root)
            for name in sorted(names):
                path = _text((here / name).as_posix())
                if matches(path) or ("/" not in pattern and matches(_text(name))):
                    found.append(path)
                    if len(found) > limit:
                        return found
        return found

    def list(self, path: str) -> list[str]:
        """Name a directory's entries. Directories end in "/" and links in "@"."""
        relative = self._locate(path)
        with (
            self._errors(path),
            self._directory(relative.parts) as directory,
            os.scandir(directory) as entries,
        ):
            return sorted(_label(entry) for entry in entries)

    def _locate(self, path: str) -> Path:
        """Find the real path, relative to the workspace."""
        try:
            real = (self.root / path).resolve()
        except (OSError, RuntimeError, ValueError):  # a loop of links, or a bad name
            raise WorkspaceError(f"{path!r} is not a usable path") from None
        if not real.is_relative_to(self.root):
            raise WorkspaceError(f"{path} is outside the workspace")
        return real.relative_to(self.root)

    @contextmanager
    def _parent(self, relative: Path, *, create: bool = False) -> Iterator[tuple[int, str]]:
        """Open the directory containing a file."""
        if not relative.name:
            raise WorkspaceError("the workspace itself is not a file")
        with self._directory(relative.parts[:-1], create=create) as directory:
            yield directory, relative.name

    @contextmanager
    def _directory(self, parts: tuple[str, ...], *, create: bool = False) -> Iterator[int]:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        current = os.open(self.root, flags)
        try:
            for part in parts:
                if create:
                    with suppress(FileExistsError):
                        os.mkdir(part, dir_fd=current)
                deeper = os.open(part, flags, dir_fd=current)
                os.close(current)
                current = deeper
            yield current
        finally:
            os.close(current)

    @contextmanager
    def _errors(self, path: str) -> Iterator[None]:
        try:
            yield
        except OSError as exc:
            raise WorkspaceError(f"{path}: {exc.strerror or type(exc).__name__}") from None


def _check_not_secret(path: str, relative: Path) -> None:
    # Also checks the name as given, because it may be a link to an ordinary name.
    if is_secret_path(relative) or is_secret_file(Path(path).name):
        raise WorkspaceError(f"{path} may hold secrets, so only the user can open it")


def _text(name: str) -> str:
    # Names can be any bytes, but must be valid text to send to a model.
    return name.encode(errors="surrogateescape").decode(errors="replace")


def _label(entry: "os.DirEntry[str]") -> str:
    name = _text(entry.name)
    if entry.is_symlink():
        return f"{name}@"
    return f"{name}/" if entry.is_dir(follow_symlinks=False) else name
