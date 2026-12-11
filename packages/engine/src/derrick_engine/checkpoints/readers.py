"""Ways to read a workspace's files."""

import os
import time
from collections.abc import Mapping
from typing import BinaryIO

from derrick_engine.checkpoints.contents import Contents, identify
from derrick_engine.checkpoints.records import CheckpointError
from derrick_engine.config import CheckpointSettings

type Known = dict[str, list[int | str]]
"""For each path: what its file looked like from outside, and the ID of its contents."""

# A file changed this recently might change again without looking any different.
_UNCERTAIN_NS = 2_000_000_000


class Measure:
    """Counts files, stopping if there are too many to save."""

    def __init__(self, limits: CheckpointSettings | None) -> None:
        self.bytes = 0
        self._files = 0
        self._limits = limits

    def __call__(self, path: str, info: os.stat_result, file: BinaryIO) -> str:
        self._files += 1
        self.bytes += info.st_size
        if self._limits:
            if self._files > self._limits.max_files:
                raise CheckpointError(f"there are more than {self._limits.max_files:,} files")
            if self.bytes > self._limits.max_megabytes * 1_000_000:
                raise CheckpointError(
                    f"the files are larger than {self._limits.max_megabytes:,} MB"
                )
        return self.identify(path, info, file)

    def identify(self, path: str, info: os.stat_result, file: BinaryIO) -> str:
        return ""


class Identify(Measure):
    """Identifies each file's contents, reading only those that have changed."""

    def __init__(
        self, limits: CheckpointSettings | None, known: Mapping[str, list[int | str]]
    ) -> None:
        super().__init__(limits)
        self.known: Known = {}
        self._before = known
        self._start = time.time_ns()

    def identify(self, path: str, info: os.stat_result, file: BinaryIO) -> str:
        # Programs can set the modification time, but not the change time.
        look = [info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino]
        before = self._before.get(path)
        content_id = str(before[-1]) if before and before[:-1] == look else None
        if content_id is None or not self.can_reuse(content_id):
            content_id = self.read(file)
        if info.st_ctime_ns < self._start - _UNCERTAIN_NS:
            self.known[path] = [*look, content_id]
        return content_id

    def can_reuse(self, content_id: str) -> bool:
        return True

    def read(self, file: BinaryIO) -> str:
        return identify(file)


class Save(Identify):
    """Also saves a copy of each."""

    def __init__(
        self,
        limits: CheckpointSettings | None,
        known: Mapping[str, list[int | str]],
        contents: Contents,
    ) -> None:
        super().__init__(limits, known)
        self._contents = contents

    def can_reuse(self, content_id: str) -> bool:
        return self._contents.keep(content_id)

    def read(self, file: BinaryIO) -> str:
        return self._contents.add(file)
