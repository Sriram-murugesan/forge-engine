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
# Results shorter than this aren't worth removing.
_MIN_RESULT = 300
_MAX_PROMPT = 4000
_EMPTIED = "[Removed to save space. Use the tool again if you need this.]"
_ASK_FOR_SUMMARY = "What has happened so far?"


class Conversation:
    """Keeps history in a form every provider accepts.

    Providers reject a history in which a tool call has no result, or two share an ID.
    """

    def __init__(self, messages: Sequence[Message] = ()) -> None:
        """`messages` are from earlier. They may stop partway, if Derrick was killed."""
        self._messages: list[Message] = list(messages)
        self._call_ids: set[str] = set()
        self._unanswered: list[str] = []
        # What the model doesn't see. The messages themselves never change.
        self.emptied = 0
        """Long tool results before this position are left out."""
        self.max_result: int | None = None
        """The most characters of any tool result to show."""
        self.summarized = 0
        """Messages before this position are replaced by a summary."""
        self._summary = ""
        self._ignored = {
            i
            for i, message in enumerate(messages)
            if isinstance(message, UserMessage)
            and (i + 1 == len(messages) or isinstance(messages[i + 1], UserMessage))
        }
        """Prompts that older versions saved but that got no answer. Like a prompt that fails now,
        they aren't shown to the model again, as they may be why it failed. They stay, because
        what is saved is never changed, and positions here are positions in the saved session."""
        for message in messages:
            if isinstance(message, AssistantMessage):
                self._unanswered = [call.id for call in message.tool_calls]
                self._call_ids.update(self._unanswered)
            elif isinstance(message, ToolMessage) and message.tool_call_id in self._unanswered:
                self._unanswered.remove(message.tool_call_id)
        self.end_task()

    @property
    def messages(self) -> Sequence[Message]:
        """Everything, to be saved."""
        return tuple(self._messages)

    @property
    def visible(self) -> Sequence[Message]:
        """What to send to the model."""
        if not self.summarized:
            return self.after(0)
        start: list[Message] = [
            UserMessage(content=_ASK_FOR_SUMMARY),
            # Not from the user, because it may repeat things that weren't.
            AssistantMessage(content=self._summary),
        ]
        if not isinstance(self._messages[self.summarized], UserMessage):
            # Partway through a task, so repeat what was asked for.
            prompt = next(
                m
                for i, m in reversed(list(enumerate(self._messages[: self.summarized])))
                if isinstance(m, UserMessage) and i not in self._ignored
            )
            start.append(UserMessage(content=shorten(prompt.content, _MAX_PROMPT)))
        return (*start, *self.after(self.summarized))

    def after(self, position: int) -> Sequence[Message]:
        """What the model would see of the messages from a position."""
        return tuple(
            self._show(i) for i in range(position, len(self._messages)) if i not in self._ignored
        )

    @property
    def steps(self) -> Sequence[int]:
        """The positions where the conversation can be cut without parting a call and result."""
        return [i for i, m in enumerate(self._messages) if not isinstance(m, ToolMessage)]

    def replace_start(self, position: int, summary: str) -> None:
        self.summarized, self._summary = position, summary

    def transcript(self, end: int, max_chars: int) -> str:
        """What isn't in the summary yet, up to a position, to be added to it."""
        parts = [f"Summary of what came before: {self._summary}"] if self._summary else []
        for i, message in enumerate(self._messages[self.summarized : end], self.summarized):
            if i in self._ignored:
                continue
            parts.append(f"{message.role}: {shorten(message.content, 1500)}")
            if isinstance(message, AssistantMessage):
                parts += [
                    f"assistant used {call.name}: {shorten(call.arguments_json, 500)}"
                    for call in message.tool_calls
                ]
        return shorten("\n\n".join(parts), max_chars)

    def _show(self, position: int) -> Message:
        message = self._messages[position]
        if not isinstance(message, ToolMessage):
            return message
        content = message.content
        if position < self.emptied and len(content) > _MIN_RESULT:
            content = _EMPTIED
        elif self.max_result is not None:
            content = shorten(content, self.max_result)
        return message.model_copy(update={"content": content})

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
        # A prompt that got no response may be the reason for the failure. It was never saved.
        last = len(self._messages) - 1
        if (
            last >= 0
            and isinstance(self._messages[last], UserMessage)
            and last not in self._ignored
        ):
            self._messages.pop()


def shorten(text: str, limit: int) -> str:
    """Take out the middle, if there is too much."""
    if len(text) <= limit:
        return text
    half = limit // 2
    removed = len(text) - 2 * half
    return f"{text[:half]}\n[… {removed} characters removed …]\n{text[half + removed :]}"


def _describe(result: ExecutionResult) -> str:
    output = result.output
    if len(output) > MAX_OUTPUT_CHARS:
        output = shorten(output, MAX_OUTPUT_CHARS)
    elif result.truncated:
        output += "\n[… output was cut short …]"
    if result.status is ExecutionStatus.SUCCESS:
        return output or "(no output)"
    error = f"{result.status.value}: {result.error}"
    return f"{error}\n\nOutput before that:\n{output}" if output else error
