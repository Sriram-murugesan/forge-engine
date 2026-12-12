from typing import Any

import pytest
from derrick_engine.context import Conversation
from derrick_engine.contracts import (
    AssistantMessage,
    ExecutionResult,
    FinishReason,
    Message,
    ModelResponse,
    ToolCall,
    ToolMessage,
    UserMessage,
)


def response(*call_ids: str, text: str = "") -> ModelResponse:
    calls = tuple(ToolCall(id=i, name="t", arguments_json="{}") for i in call_ids)
    return ModelResponse(text=text, tool_calls=calls, finish_reason=FinishReason.STOP)


def result(call_id: str = "a", **fields: Any) -> ExecutionResult:
    defaults = {"call_id": call_id, "tool_name": "t", "status": "success", "duration_seconds": 0}
    return ExecutionResult.model_validate(defaults | fields)


def shown_to_model(outcome: ExecutionResult) -> str:
    conversation = Conversation()
    conversation.add_response(response(outcome.call_id))
    conversation.add_result(outcome)
    message = conversation.messages[-1]
    assert isinstance(message, ToolMessage)
    return message.content


class TestResults:
    @pytest.mark.parametrize(
        ("outcome", "expected"),
        [
            (result(output="hi"), "hi"),
            (result(), "(no output)"),
            (result(status="denied", error="no"), "denied: no"),
            (
                result(status="error", error="no", output="hi"),
                "error: no\n\nOutput before that:\nhi",
            ),
            (result(output="hi", truncated=True), "hi\n[… output was cut short …]"),
        ],
    )
    def test_description(self, outcome: ExecutionResult, expected: str) -> None:
        assert shown_to_model(outcome) == expected

    def test_long_output_keeps_both_ends(self) -> None:
        content = shown_to_model(result(output="START" + "x" * 50_000 + "END"))
        assert content.startswith("START")
        assert content.endswith("END")
        assert "30008 characters removed" in content
        assert len(content) < 20_100


class TestCallIds:
    def test_repeated_ids_are_replaced(self) -> None:
        conversation = Conversation()
        first, second = conversation.add_response(response("a", "a"))
        conversation.add_result(result(first.id))
        conversation.add_result(result(second.id))
        (third,) = conversation.add_response(response("a"))
        assert first.id == "a"
        assert len({first.id, second.id, third.id}) == 3
        message = conversation.messages[0]
        assert isinstance(message, AssistantMessage)
        assert message.tool_calls == (first, second)


class TestEndTask:
    def test_unanswered_calls_are_closed(self) -> None:
        conversation = Conversation()
        conversation.add_prompt("hi")
        conversation.add_response(response("a", "b"))
        conversation.add_result(result("a"))
        conversation.end_task()
        last = conversation.messages[-1]
        assert isinstance(last, ToolMessage)
        assert (last.tool_call_id, "Not run" in last.content) == ("b", True)

    def test_unanswered_prompt_is_removed(self) -> None:
        conversation = Conversation()
        conversation.add_prompt("one")
        conversation.add_response(response(text="ok"))
        conversation.add_prompt("two")
        conversation.end_task()
        assert len(conversation.messages) == 2

    def test_saved_unanswered_prompt_is_kept_but_not_shown(self) -> None:
        """Version 0.1 saved prompts that got no answer. Positions must match what is saved."""
        saved: list[Message] = [
            UserMessage(content="one"),
            AssistantMessage(content="ok"),
            UserMessage(content="never answered"),
        ]
        conversation = Conversation(saved)
        assert conversation.messages == tuple(saved)
        conversation.add_prompt("two")
        assert [m.content for m in conversation.messages][-2:] == ["never answered", "two"]
        assert [m.content for m in conversation.visible] == ["one", "ok", "two"]
        assert "never answered" not in conversation.transcript(4, 10_000)

        conversation.add_response(response(text="done"))
        again = Conversation(conversation.messages)  # as when continued later
        assert [m.content for m in again.visible] == ["one", "ok", "two", "done"]

    def test_finished_task_is_kept(self) -> None:
        conversation = Conversation()
        conversation.add_prompt("one")
        conversation.add_response(response(text="ok"))
        conversation.end_task()
        assert [type(m) for m in conversation.messages] == [UserMessage, AssistantMessage]
