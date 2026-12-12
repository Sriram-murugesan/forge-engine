"""That each benchmark's check can tell whether its task was done."""

import json
from pathlib import Path

import pytest
from derrick_engine.contracts import (
    ExecutionResult,
    ExecutionStatus,
    FailureReason,
    TaskFailed,
    ToolCall,
    ToolCallRequested,
    ToolExecutionFinished,
)
from derrick_engine.sandbox import Sandbox

from benchmarks.__main__ import check, trace_event, write
from benchmarks.tasks import TASKS, Task

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.name)
async def test_check(sandbox: Sandbox, tmp_path: Path, task: Task) -> None:
    write(tmp_path, task.files)
    assert await check(sandbox, tmp_path, task)
    write(tmp_path, task.solution)
    assert await check(sandbox, tmp_path, task) == ""


class TestTrace:
    def test_keeps_calls_without_secrets(self) -> None:
        arguments = json.dumps({"command": "echo hi", "content": "password: hunter2-horse"})
        call = ToolCall(id="c", name="run_command", arguments_json=arguments)
        kept = trace_event(ToolCallRequested(task_id="t", sequence=0, call=call))
        assert kept is not None
        assert kept["arguments"]["command"] == "echo hi"
        assert "hunter2" not in json.dumps(kept)

    def test_keeps_unreadable_arguments(self) -> None:
        call = ToolCall(id="c", name="run_command", arguments_json="{not json")
        kept = trace_event(ToolCallRequested(task_id="t", sequence=0, call=call))
        assert kept == {"call": "run_command", "arguments": "{not json"}

    def test_never_keeps_provider_messages(self) -> None:
        event = TaskFailed(
            task_id="t", sequence=0, reason=FailureReason.PROVIDER_ERROR, message="org_12345"
        )
        assert "org_12345" not in json.dumps(trace_event(event))

    def test_results_are_short(self) -> None:
        result = ExecutionResult(
            call_id="c",
            tool_name="read_file",
            status=ExecutionStatus.SUCCESS,
            output="x" * 10_000,
            duration_seconds=0,
        )
        kept = trace_event(ToolExecutionFinished(task_id="t", sequence=0, result=result))
        assert kept is not None
        assert len(kept["output"]) == 200
