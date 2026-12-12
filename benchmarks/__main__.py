"""Runs the benchmarks. See README.md."""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import IO, Any

from derrick_cli.models import UsageError, parse_model
from derrick_engine.config import ConfigError, load_config
from derrick_engine.contracts import (
    ModelCallCompleted,
    ModelRef,
    PermissionDecision,
    PermissionRequested,
    ResolvePermission,
    StartTask,
    TaskCancelled,
    TaskCompleted,
    TaskFailed,
    TaskLimits,
    TaskOrigin,
    ToolCallRequested,
    ToolExecutionFinished,
    new_id,
)
from derrick_engine.host import Engine, open_engine
from derrick_engine.sandbox import Sandbox, Workspace, remove_secrets

from benchmarks.tasks import TASKS, Task

RESULTS = Path(__file__).parent / "results.jsonl"
TRACES = Path(__file__).parent / "traces"
"""What each run did, to explain a failure without running it again. Not committed."""
_LIMITS = TaskLimits(max_iterations=40, timeout_seconds=600)


def write(directory: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


async def check(sandbox: Sandbox, directory: Path, task: Task) -> str:
    """Return what is wrong, or nothing if the task was done."""
    (directory / "_check.py").write_text(task.check)
    async with asyncio.timeout(60):
        result = await sandbox.run("python3 -B _check.py", Workspace(directory))
    if not result.exit_code:
        return ""
    return (result.output.strip().splitlines() or ["failed"])[-1][:200]


def cleaned(value: Any, limit: int = 500) -> Any:
    """Without secrets, and short. Strings inside JSON are cleaned one by one."""
    if isinstance(value, str):
        return remove_secrets(value)[:limit]
    if isinstance(value, dict):
        return {remove_secrets(str(key)): cleaned(item, limit) for key, item in value.items()}
    if isinstance(value, list):
        return [cleaned(item, limit) for item in value]
    return value


def arguments(text: str) -> Any:
    try:
        return cleaned(json.loads(text))
    except ValueError:
        return cleaned(text)


def trace_event(event: object) -> dict[str, Any] | None:
    """What to keep of an event. Never a provider's message, which can name the user's account."""
    match event:
        case ToolCallRequested():
            return {"call": event.call.name, "arguments": arguments(event.call.arguments_json)}
        case PermissionRequested():
            return {"asked": event.call.name, "for": sorted(event.permissions)}
        case ToolExecutionFinished():
            return {
                "result": event.result.tool_name,
                "status": event.result.status.value,
                "error": cleaned(event.result.error or ""),
                "output": cleaned(event.result.output, 200),
            }
        case TaskCompleted():
            return {"answer": cleaned(event.text, 2000)}
        case TaskFailed():
            return {"failed": event.reason.value}
        case TaskCancelled():
            return {"cancelled": True}
        case _:
            return None


async def attempt(
    engine: Engine, model: ModelRef, task: Task, trace: IO[str] | None = None
) -> dict[str, Any]:
    assert engine.sandbox is not None  # noqa: S101 - checked when starting
    calls = tokens = tools = 0
    outcome = ""
    start = monotonic()
    with TemporaryDirectory(prefix="derrick-benchmark-") as name:
        workspace = Path(name)
        write(workspace, task.files)
        with engine.runtime.subscribe() as events:
            engine.runtime.send(
                StartTask(
                    request_id=new_id(),
                    session_id=new_id(),
                    prompt=task.prompt,
                    model=model,
                    workspace=workspace,
                    limits=_LIMITS,
                )
            )
            async for event in events:
                if trace is not None and (kept := trace_event(event)) is not None:
                    trace.write(json.dumps(kept) + "\n")
                match event:
                    case PermissionRequested():
                        engine.runtime.send(
                            ResolvePermission(
                                task_id=event.task_id,
                                permission_request_id=event.permission_request_id,
                                decision=PermissionDecision.ALLOW_ONCE
                                if event.call.name != "remember"
                                else PermissionDecision.DENY,
                            )
                        )
                    case ModelCallCompleted():
                        calls += 1
                        if event.usage:
                            tokens += event.usage.input_tokens + event.usage.output_tokens
                    case ToolCallRequested():
                        tools += 1
                    case TaskFailed():
                        # Not the message, which can include details of the user's account.
                        outcome = event.reason.value
                        break
                    case TaskCancelled():
                        outcome = "cancelled"
                        break
                    case TaskCompleted():
                        break
                    case _:
                        pass
        seconds = round(monotonic() - start)
        wrong = await check(engine.sandbox, workspace, task)
        if trace is not None:
            trace.write(json.dumps({"checked": wrong or "passed"}) + "\n")
    return {
        "time": f"{datetime.now(UTC):%Y-%m-%d %H:%M}",
        "model": f"{model.provider}/{model.model}",
        "task": task.name,
        "passed": not wrong and not outcome,
        "problem": outcome or wrong,
        "model_calls": calls,
        "tool_calls": tools,
        "tokens": tokens,
        "seconds": seconds,
    }


async def main(model_name: str, names: Sequence[str]) -> int:
    config = load_config()
    model = parse_model(model_name, config)
    tasks = [task for task in TASKS if not names or task.name in names]
    if len(tasks) < len(names):
        raise UsageError(f"the tasks are: {', '.join(task.name for task in TASKS)}")
    passed = 0
    async with open_engine(config, TaskOrigin.CLI) as engine:
        if engine.sandbox is None:
            raise UsageError("the sandbox doesn't work. To find out why: derrick doctor")
        for task in tasks:
            started = datetime.now(UTC)
            TRACES.mkdir(exist_ok=True)
            path = TRACES / f"{started:%Y%m%d-%H%M%S}-{task.name}.jsonl"
            with path.open("w") as trace:
                result = await attempt(engine, model, task, trace)
            result["trace"] = str(path.relative_to(RESULTS.parent))
            passed += result["passed"]
            with RESULTS.open("a") as file:
                file.write(json.dumps(result) + "\n")
            sys.stdout.write(
                f"{'pass' if result['passed'] else 'FAIL'}  {task.name:<14}"
                f"{result['seconds']:>4}s {result['model_calls']:>3} calls "
                f"{result['tokens']:>8,} tokens  {result['problem']}\n"
            )
            sys.stdout.flush()
    sys.stdout.write(f"{passed} of {len(tasks)} passed\n")
    return 0 if passed == len(tasks) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="benchmarks")
    parser.add_argument("model", help="provider/model")
    parser.add_argument("tasks", nargs="*", help="only these")
    options = parser.parse_args()
    try:
        # Otherwise these would fill the user's own list of conversations.
        with TemporaryDirectory(prefix="derrick-benchmark-") as data:
            os.environ["XDG_DATA_HOME"] = data
            sys.exit(asyncio.run(main(options.model, options.tasks)))
    except (ConfigError, UsageError) as exc:
        sys.exit(f"Error: {exc}")
