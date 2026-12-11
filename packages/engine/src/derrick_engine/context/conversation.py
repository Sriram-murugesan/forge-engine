"""The messages exchanged so far in a session."""

from collections.abc import Sequence

from derrick_engine.contracts import (
    AssistantMessage,
    ExecutionResult,
    ExecutionStatus,
    Message,
    ModelResponse,
    ToolCall,
    ToolMessage,
    UserMessage,
    new_id,
)

MAX_OUTPUT_CHARS = 20_000


class Conversation:
    """Keeps history in a form every provider accepts.

    Providers reject a history in which a tool call has no result, or two share an ID.
    """

    def __init__(self, messages: Sequence[Message] = ()) -> None:
        """`messages` are from earlier. They may stop partway, if Derrick was killed."""
        self._messages: list[Message] = list(messages)
        self._call_ids: set[str] = set()
        self._unanswered: list[str] = []
        for message in messages:
            if isinstance(message, AssistantMessage):
                self._unanswered = [call.id for call in message.tool_calls]
                self._call_ids.update(self._unanswered)
            elif isinstance(message, ToolMessage) and message.tool_call_id in self._unanswered:
                self._unanswered.remove(message.tool_call_id)
        self.end_task()

    @property
    def messages(self) -> Sequence[Message]:
        return tuple(self._messages)

    def add_prompt(self, text: str) -> None:
        self._messages.append(UserMessage(content=text))

    def add_response(self, response: ModelResponse) -> Sequence[ToolCall]:
        """Add a model's response, returning its tool calls with unique IDs."""
        calls: list[ToolCall] = []
        for call in response.tool_calls:
            if call.id in self._call_ids:  # some models start again from "call_0"
                call = call.model_copy(update={"id": f"call_{new_id()}"})
            self._call_ids.add(call.id)
            calls.append(call)
        self._unanswered = [call.id for call in calls]
        self._messages.append(AssistantMessage(content=response.text, tool_calls=tuple(calls)))
        return calls

    def add_result(self, result: ExecutionResult) -> None:
        self._unanswered.remove(result.call_id)
        self._messages.append(ToolMessage(tool_call_id=result.call_id, content=_describe(result)))

    def end_task(self) -> None:
        """Tidy up, so that another task can follow however this one ended."""
        for call_id in self._unanswered:
            self._messages.append(
                ToolMessage(tool_call_id=call_id, content="Not run: the task was stopped.")
            )
        self._unanswered = []
        # A prompt that got no response may be the reason for the failure.
        if self._messages and isinstance(self._messages[-1], UserMessage):
            self._messages.pop()


def _describe(result: ExecutionResult) -> str:
    output = result.output
    if len(output) > MAX_OUTPUT_CHARS:
        half = MAX_OUTPUT_CHARS // 2
        removed = len(output) - 2 * half
        output = f"{output[:half]}\n[… {removed} characters removed …]\n{output[-half:]}"
    elif result.truncated:
        output += "\n[… output was cut short …]"
    if result.status is ExecutionStatus.SUCCESS:
        return output or "(no output)"
    error = f"{result.status.value}: {result.error}"
    return f"{error}\n\nOutput before that:\n{output}" if output else error
