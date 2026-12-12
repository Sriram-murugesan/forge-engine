"""Keeping a conversation small enough for the model."""

import json
from collections.abc import Awaitable, Callable, Sequence

from derrick_engine.context.conversation import Conversation, shorten
from derrick_engine.contracts import (
    AssistantMessage,
    Message,
    ModelCapabilities,
    SystemMessage,
    TokenUsage,
    ToolDefinition,
    ToolMessage,
)

# For models that don't say how much they can take.
ASSUMED_TOKENS = 32_000
MAX_RESERVED_TOKENS = 16_000
MIN_CHARS = 2000
MIN_RESULT = 500
NO_SUMMARY = "(The earlier part of this conversation was too long to keep, and has been lost.)"

type Summarize = Callable[[str], Awaitable[str]]


class ContextWindow:
    """How much one model can take.

    Nobody but the provider knows exactly how many tokens a text is, so this estimates,
    and corrects itself each time the provider says.
    """

    def __init__(self, capabilities: ModelCapabilities, tools: Sequence[ToolDefinition]) -> None:
        tokens = capabilities.context_window or ASSUMED_TOKENS
        # Room for the answer.
        self._tokens = tokens - min(tokens // 4, MAX_RESERVED_TOKENS)
        self._chars_per_token = 3.0
        self._tools = sum(
            len(tool.name) + len(tool.description) + len(json.dumps(tool.input_schema))
            for tool in tools
        )
        self._sent = 0

    def prepare(self, messages: Sequence[Message]) -> None:
        """Note what is about to be sent."""
        self._sent = self._tools + size(messages)

    def learn(self, usage: TokenUsage | None) -> None:
        """Note how many tokens it turned out to be."""
        if usage and usage.input_tokens > 0 and self._sent:
            self._chars_per_token = min(4.0, max(1.5, self._sent / usage.input_tokens))

    def shrink(self) -> None:
        """What was sent turned out to be too much."""
        used = int(self._sent / self._chars_per_token)
        self._tokens = int(min(self._tokens, used) * 0.6)

    async def fit(
        self, system: SystemMessage, conversation: Conversation, summarize: Summarize
    ) -> bool:
        """Make the conversation fit, returning whether anything more had to be left out.

        Old tool results go first, as they can be asked for again. Then older messages are
        replaced by a summary.
        """
        budget = int(self._tokens * self._chars_per_token) - self._tools - size([system])
        budget = max(budget, MIN_CHARS)
        conversation.max_result = None
        if size(conversation.visible) <= budget:
            return False

        # No one result may crowd out everything else.
        conversation.max_result = max(MIN_RESULT, budget // 4)
        if size(conversation.visible) <= budget:
            return False

        changed = False
        steps = conversation.steps
        if (cutoff := steps[-2:][0]) > conversation.emptied:
            conversation.emptied = cutoff
            changed = True
        if size(conversation.visible) > budget * 0.6:
            # Keep as many steps as fit, and always the last.
            cut = next(
                (step for step in steps if size(conversation.after(step)) <= budget * 0.4),
                steps[-1],
            )
            if cut > conversation.summarized:
                text = await summarize(conversation.transcript(cut, int(budget * 0.6)))
                conversation.replace_start(
                    cut, shorten(text.strip(), int(budget * 0.2)) or NO_SUMMARY
                )
                changed = True
        if size(conversation.visible) > budget:
            results = [m for m in conversation.visible if isinstance(m, ToolMessage)]
            others = size(conversation.visible) - size(results)
            if results:
                conversation.max_result = max(MIN_RESULT, (budget - others) // len(results))
        return changed


def size(messages: Sequence[Message]) -> int:
    """In characters, about."""
    total = 0
    for message in messages:
        total += len(message.content) + 20
        if isinstance(message, AssistantMessage):
            total += sum(len(c.name) + len(c.arguments_json) + 40 for c in message.tool_calls)
    return total
