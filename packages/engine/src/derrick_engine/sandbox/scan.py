"""Finding what in a workspace needs special treatment."""

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from derrick_engine.instructions import WORKSPACE_FILE
from derrick_engine.sandbox.errors import WorkspaceError
from derrick_engine.sandbox.secrets import (
    holds_private_key,
    is_secret_directory,
    is_secret_file,
    is_sensitive_path,
)

# Changing these could run code outside the sandbox, or give Derrick new instructions.
PROTECTED_NAMES = frozenset({".git"})
PROTECTED_PATHS = frozenset({Path(WORKSPACE_FILE)})

type Identity = tuple[int, int]
"""A file's device and inode."""

_MAX_HIDDEN = 1000
_MAX_KEY_BYTES = 1_000_000
# Private keys are often in files with these, or no, extensions.
_KEY_SUFFIXES = frozenset({"", ".pem", ".key", ".ppk", ".priv", ".private", ".txt"})


@dataclass(frozen=True)
class Found:
    """What needs special treatment in a workspace."""

    protected: list[Path] = field(default_factory=list)
    """`.git` and `DERRICK.md`."""
    secret_files: list[Path] = field(default_factory=list)
    """Including other names for them, such as hard links."""
    secret_directories: list[Path] = field(default_factory=list)
    sensitive_files: list[Path] = field(default_factory=list)
    """Files that may hold secrets, which commands see only if the user allows it."""
    secret_identities: frozenset[Identity] = frozenset()

    def hidden(self, *, sensitive: bool = True) -> frozenset[Identity]:
        """What commands can't change, by identity, so that it's recognized if moved.

        `sensitive` includes files whose names suggest secrets, which commands see as empty
        unless the user has allowed them.
        """
        found: set[Identity] = set()
        also = self.sensitive_files if sensitive else ()
        for path in (*self.protected, *self.secret_files, *self.secret_directories, *also):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            found.add((info.st_dev, info.st_ino))
        return frozenset(found)


def scan(root: Path) -> Found:
    """Search the whole workspace.

    No directory is skipped, because a command could move a secret into it. Raises
    `WorkspaceError` if there is too much to hide.
    """
    found = Found(protected=[path for name in PROTECTED_PATHS if _is_real(path := root / name)])
    files: set[Path] = set()
    directories: set[Path] = set()
    sensitive: set[Path] = set()
    identities: set[Identity] = set()
    every_file: dict[Identity, list[Path]] = {}
    device = root.stat().st_dev

    # Plain strings, as Path is slow for this many.
    pending = [("", str(root))]
    while pending:
        relative_here, here = pending.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue  # then commands can't read it either
        for entry in entries:
            path = Path(entry.path)
            name = entry.name
            relative = f"{relative_here}{name}"
            try:
                is_directory = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            if name in PROTECTED_NAMES:
                if not entry.is_symlink():
                    found.protected.append(path)
                continue  # not searched further: commands can't change it
            if is_file:
                every_file.setdefault((device, entry.inode()), []).append(path)
            if is_secret_file(name) or is_secret_directory(name):
                # Links are followed, to hide what they lead to.
                real = path.resolve()
                if real == root or not real.is_relative_to(root):
                    continue  # outside, so not visible anyway
                if real.is_file() and is_secret_file(name):
                    files.add(real)
                elif real.is_dir() and is_secret_directory(name):
                    directories.add(real)
                    identities.update(_identities(real))
                continue
            if is_file and _holds_private_key(entry):
                files.add(path)
            elif (is_file or entry.is_symlink()) and is_sensitive_path(relative):
                real = path.resolve()
                if real.is_file() and real.is_relative_to(root):
                    sensitive.add(real)
            if is_directory:
                pending.append((f"{relative}/", entry.path))

    for file in files:
        try:
            info = file.stat()
        except OSError:
            continue
        identities.add((info.st_dev, info.st_ino))
    # Other names for the same file show the same secret.
    for identity in identities:
        files.update(every_file.get(identity, ()))
    files = {file for file in files if not directories.intersection(file.parents)}
    sensitive -= files
    if len(files) + len(directories) + len(sensitive) + len(found.protected) > _MAX_HIDDEN:
        raise WorkspaceError("the workspace has too many files that hold secrets to hide them all")
    found.secret_files.extend(sorted(files))
    found.secret_directories.extend(sorted(directories))
    found.sensitive_files.extend(sorted(sensitive))
    return Found(
        protected=found.protected,
        secret_files=found.secret_files,
        secret_directories=found.secret_directories,
        sensitive_files=found.sensitive_files,
        secret_identities=frozenset(identities),
    )


def _identities(directory: Path) -> set[Identity]:
    """Of every file in a directory of secrets."""
    found: set[Identity] = set()
    for parent, _, names in os.walk(directory):
        for name in names:
            try:
                info = os.lstat(os.path.join(parent, name))  # noqa: PTH118 - faster
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                found.add((info.st_dev, info.st_ino))
    return found


def _holds_private_key(entry: "os.DirEntry[str]") -> bool:
    """Tell private keys from certificates, which are public and often needed."""
    if Path(entry.name).suffix.lower() not in _KEY_SUFFIXES:
        return False
    try:
        if entry.stat(follow_symlinks=False).st_size > _MAX_KEY_BYTES:
            return entry.name.lower().endswith((".pem", ".key"))
        with open(entry.path, "rb") as file:  # noqa: PTH123 - an entry, not a Path
            return holds_private_key(file.read(_MAX_KEY_BYTES))
    except OSError:  # then the sandbox can't read it either
        return False


def _is_real(path: Path) -> bool:
    return path.exists() and not path.is_symlink()
