import json
from pathlib import Path
from typing import Any

import pytest
from derrick_engine.contracts import (
    AGENT_COMMAND_ADAPTER,
    AGENT_EVENT_ADAPTER,
    AgentEvent,
    AgentTask,
    ExecutionResult,
    ExecutionStatus,
    InvalidTaskTransitionError,
    InvalidToolArgumentsError,
    ModelCapabilities,
    ModelRef,
    ModelRequest,
    Permission,
    PermissionRequested,
    ProviderError,
    ProviderErrorKind,
    StartTask,
    TaskCancelled,
    TaskOrigin,
    TaskStatus,
    ToolCall,
    ToolDefinition,
    ToolExecutionFinished,
    ToolMessage,
)
from pydantic import ValidationError

MODEL = ModelRef(provider="ollama", model="qwen3:4b")
CALL = ToolCall(id="c1", name="read_file", arguments_json='{"path": "a.txt"}')


def make_task(**overrides: Any) -> AgentTask:
    fields = {"session_id": "s1", "prompt": "hi", "model": MODEL, "origin": TaskOrigin.CLI}
    return AgentTask.model_validate(fields | overrides)


def make_tool(**overrides: Any) -> ToolDefinition:
    fields = {
        "name": "read_file",
        "description": "Read a file",
        "input_schema": {"type": "object"},
        "permissions": {Permission.FILESYSTEM_READ},
    }
    return ToolDefinition.model_validate(fields | overrides)


class TestBase:
    def test_fields_cannot_be_reassigned(self) -> None:
        with pytest.raises(ValidationError, match="frozen"):
            make_task().prompt = "changed"  # type: ignore[misc]

    def test_unknown_fields_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="extra"):
            make_task(surprise=1)


class TestTools:
    @pytest.mark.parametrize("name", ["", "has space", "a.b", "a" * 65, "rm;ls", "name\n"])
    def test_invalid_names_are_rejected(self, name: str) -> None:
        with pytest.raises(ValidationError):
            make_tool(name=name)

    def test_schema_must_describe_an_object(self) -> None:
        with pytest.raises(ValidationError, match="object"):
            make_tool(input_schema={"type": "string"})

    def test_permissions_must_be_stated(self) -> None:
        with pytest.raises(ValidationError, match="permissions"):
            ToolDefinition.model_validate(
                {"name": "t", "description": "d", "input_schema": {"type": "object"}}
            )

    @pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
    def test_timeout_must_be_positive_and_finite(self, timeout: float) -> None:
        with pytest.raises(ValidationError):
            make_tool(timeout_seconds=timeout)

    def test_arguments_are_parsed(self) -> None:
        assert CALL.parse_arguments() == {"path": "a.txt"}

    @pytest.mark.parametrize(
        "arguments",
        [
            "",
            "{",
            "[]",
            "null",
            '{"a": NaN}',
            '{"a": Infinity}',
            '{"a": 1e999}',
            '{"a": ' + "9" * 5000 + "}",
            '{"a": ' + "[" * 100_000 + "]" * 100_000 + "}",
        ],
        ids=["empty", "cut-off", "list", "null", "nan", "inf", "overflow", "huge-int", "deep"],
    )
    def test_bad_arguments_raise_one_error_type(self, arguments: str) -> None:
        with pytest.raises(InvalidToolArgumentsError, match="read_file"):
            ToolCall(id="c", name="read_file", arguments_json=arguments).parse_arguments()


class TestModel:
    def test_capabilities_default_to_unsupported(self) -> None:
        capabilities = ModelCapabilities()
        assert not capabilities.tool_calling
        assert not capabilities.streaming
        assert not capabilities.structured_output

    def test_messages_are_told_apart_by_role(self) -> None:
        request = ModelRequest.model_validate(
            {"model": "m", "messages": [{"role": "tool", "tool_call_id": "c", "content": "x"}]}
        )
        assert isinstance(request.messages[0], ToolMessage)

    def test_unknown_role_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ModelRequest.model_validate(
                {"model": "m", "messages": [{"role": "developer", "content": "x"}]}
            )

    @pytest.mark.parametrize(
        ("kind", "retryable"),
        [
            (ProviderErrorKind.RATE_LIMITED, True),
            (ProviderErrorKind.TIMEOUT, True),
            (ProviderErrorKind.UNAVAILABLE, True),
            (ProviderErrorKind.AUTHENTICATION, False),
            (ProviderErrorKind.INVALID_REQUEST, False),
            (ProviderErrorKind.UNSUPPORTED, False),
            (ProviderErrorKind.INVALID_RESPONSE, False),
        ],
    )
    def test_only_transient_errors_are_retryable(
        self, kind: ProviderErrorKind, retryable: bool
    ) -> None:
        assert ProviderError(kind, "boom").retryable is retryable


class TestTask:
    def test_workspace_must_be_absolute(self) -> None:
        with pytest.raises(ValidationError, match="absolute"):
            make_task(workspace=Path("src"))

    @pytest.mark.parametrize("iterations", [0, 1001])
    def test_iterations_are_bounded(self, iterations: int) -> None:
        with pytest.raises(ValidationError):
            make_task(limits={"max_iterations": iterations})

    def test_allowed_transition_returns_a_copy(self) -> None:
        task = make_task()
        assert task.with_status(TaskStatus.RUNNING).status is TaskStatus.RUNNING
        assert task.status is TaskStatus.PENDING

    @pytest.mark.parametrize(
        "terminal", [TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED]
    )
    def test_finished_tasks_cannot_restart(self, terminal: TaskStatus) -> None:
        assert terminal.is_terminal
        with pytest.raises(InvalidTaskTransitionError):
            make_task(status=terminal).with_status(TaskStatus.RUNNING)

    def test_task_cannot_complete_while_waiting_for_permission(self) -> None:
        with pytest.raises(InvalidTaskTransitionError):
            make_task(status=TaskStatus.WAITING_FOR_PERMISSION).with_status(TaskStatus.COMPLETED)


class TestExecutionResult:
    def test_success_cannot_have_an_error(self) -> None:
        with pytest.raises(ValidationError, match="error"):
            make_result(status=ExecutionStatus.SUCCESS, error="x")

    @pytest.mark.parametrize("status", set(ExecutionStatus) - {ExecutionStatus.SUCCESS})
    def test_other_statuses_need_an_error(self, status: ExecutionStatus) -> None:
        with pytest.raises(ValidationError, match="error"):
            make_result(status=status)

    def test_denied_call_cannot_have_output(self) -> None:
        with pytest.raises(ValidationError, match="never ran"):
            make_result(status=ExecutionStatus.DENIED, error="denied", output="data")

    def test_output_cannot_be_marked_trusted(self) -> None:
        with pytest.raises(ValidationError):
            make_result(trust="trusted")


def make_result(**overrides: Any) -> ExecutionResult:
    fields = {"call_id": "c1", "tool_name": "t", "status": "success", "duration_seconds": 0.1}
    return ExecutionResult.model_validate(fields | overrides)


class TestProtocol:
    START = {  # noqa: RUF012
        "type": "start_task",
        "request_id": "r1",
        "session_id": "s1",
        "prompt": "hi",
        "model": {"provider": "ollama", "model": "m"},
    }

    @pytest.mark.parametrize(
        "event",
        [
            TaskCancelled(task_id="t", sequence=0),
            ToolExecutionFinished(task_id="t", sequence=1, result=make_result()),
            PermissionRequested(
                task_id="t",
                sequence=2,
                permission_request_id="p",
                call=CALL,
                permissions=frozenset({Permission.PROCESS_EXECUTE}),
            ),
        ],
    )
    def test_events_survive_json(self, event: AgentEvent) -> None:
        assert AGENT_EVENT_ADAPTER.validate_json(event.model_dump_json()) == event

    def test_command_is_parsed(self) -> None:
        command = AGENT_COMMAND_ADAPTER.validate_json(json.dumps(self.START))
        assert isinstance(command, StartTask)

    @pytest.mark.parametrize(
        "change",
        [{"origin": "cli"}, {"schema_version": 2}, {"type": "run_shell"}, {"prompt": ""}],
        ids=["claims-an-origin", "unknown-version", "unknown-type", "empty-prompt"],
    )
    def test_bad_commands_are_rejected(self, change: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            AGENT_COMMAND_ADAPTER.validate_json(json.dumps(self.START | change))

    @pytest.mark.parametrize("adapter", [AGENT_COMMAND_ADAPTER, AGENT_EVENT_ADAPTER])
    def test_json_schema_can_be_generated(self, adapter: Any) -> None:
        """The browser extension's TypeScript types will be generated from this."""
        assert adapter.json_schema()["discriminator"]["propertyName"] == "type"
