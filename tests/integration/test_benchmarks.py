"""That each benchmark's check can tell whether its task was done."""

from pathlib import Path

import pytest
from derrick_engine.sandbox import Sandbox

from benchmarks.__main__ import check, write
from benchmarks.tasks import TASKS, Task

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.name)
async def test_check(sandbox: Sandbox, tmp_path: Path, task: Task) -> None:
    write(tmp_path, task.files)
    assert await check(sandbox, tmp_path, task)
    write(tmp_path, task.solution)
    assert await check(sandbox, tmp_path, task) == ""
