"""Copies of files' contents, kept outside the workspace."""

import hashlib
import os
import shutil
import time
from collections.abc import Collection
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

_CHUNK = 1 << 20
_DAY = 24 * 60 * 60


class DamagedError(Exception):
    """A saved copy is missing or isn't what was saved. The message is safe to show."""


def identify(file: BinaryIO) -> str:
    digest = hashlib.sha256()
    while chunk := file.read(_CHUNK):
        digest.update(chunk)
    return digest.hexdigest()


class Contents:
    """Each copy is named after the SHA-256 of what's in it, so is only stored once.

    Only the user can read them, as they may be private.
    """

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def add(self, file: BinaryIO) -> str:
        """Save a copy, returning its ID."""
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self._directory / f"{uuid4().hex}.tmp"
        digest = hashlib.sha256()
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
            with os.fdopen(os.open(temporary, flags, 0o600), "wb") as copy:
                while chunk := file.read(_CHUNK):
                    digest.update(chunk)
                    copy.write(chunk)
            path = self._path(digest.hexdigest())
            path.parent.mkdir(mode=0o700, exist_ok=True)
            temporary.rename(path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return digest.hexdigest()

    def keep(self, content_id: str) -> bool:
        """Whether there is a copy. If so, it won't be removed for a while."""
        path = self._path(content_id)
        try:
            if time.time() - path.stat().st_mtime > _DAY / 2:
                os.utime(path)
        except OSError:
            return False
        return True

    def copy(self, content_id: str, to: BinaryIO) -> None:
        """Raises `DamagedError`, but only after writing, so don't rely on the file until then."""
        digest = hashlib.sha256()
        try:
            with self._path(content_id).open("rb") as file:
                while chunk := file.read(_CHUNK):
                    digest.update(chunk)
                    to.write(chunk)
        except FileNotFoundError:
            raise DamagedError("the saved copy is missing") from None
        if digest.hexdigest() != content_id:
            raise DamagedError("the saved copy is damaged")

    def remove_unused(self, used: Collection[str]) -> None:
        """Remove copies that aren't needed. New ones are left, in case they're about to be."""
        oldest = time.time() - _DAY
        for path in self._directory.glob("**/*"):
            with suppress(OSError):
                if path.is_file() and path.name not in used and path.stat().st_mtime < oldest:
                    path.unlink()

    def free_space(self) -> int:
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return shutil.disk_usage(self._directory).free

    def _path(self, content_id: str) -> Path:
        return self._directory / content_id[:2] / content_id
