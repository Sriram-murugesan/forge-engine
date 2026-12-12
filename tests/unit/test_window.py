"""Keeping conversations small enough."""

import pytest
from derrick_engine.context import NO_SUMMARY, ContextWindow, Conversation
from derrick_engine.contracts import (
    AssistantMessage,
    ExecutionResult,
    ExecutionStatus,
    FinishReason,
    Message,
    ModelCapabilities,
    ModelResponse,
    SystemMessage,
    TokenUsage,
    ToolCall,
    ToolMessage,
    UserMessage,
)

pytestmark = pytest.mark.anyio


class Summarizer:
    def __init__(self, summary: str = "SUMMARY") -> None:
        self.summary = summary
        self.given: list[str] = []

    async def __call__(self, transcript: str) -> str:
        self.given.append(transcript)
        return self.summary


def add_step(conversation: Conversation, number: int, output: str) -> None:
    call = ToolCall(id=f"c{number}", name="t", arguments_json="{}")
    conversation.add_response(
        ModelResponse(text=f"step {number}", tool_calls=(call,), finish_reason=FinishReason.STOP)
    )
    conversation.add_result(
        ExecutionResult(
            call_id=call.id,
            tool_name="t",
            status=ExecutionStatus.SUCCESS,
            output=output,
            duration_seconds=0,
        )
    )


def window(tokens: int) -> ContextWindow:
    return ContextWindow(ModelCapabilities(context_window=tokens), ())


async def fit(size: ContextWindow, conversation: Conversation, summarize: Summarizer) -> bool:
    return await size.fit(SystemMessage(content="s"), conversation, summarize)


def chars(messages: tuple[Message, ...]) -> int:
    return sum(len(message.content) for message in messages)


def check_valid(conversation: Conversation) -> None:
    """What providers insist on."""
    visible = conversation.visible
    assert isinstance(visible[0], UserMessage)
    waiting: list[str] = []
    for message in visible:
        if isinstance(message, ToolMessage):
            waiting.remove(message.tool_call_id)
        else:
            assert not waiting
            if isinstance(message, AssistantMessage):
                waiting = [call.id for call in message.tool_calls]
    assert not waiting


async def test_short_conversations_are_untouched() -> None:
    conversation, summarize = Conversation(), Summarizer()
    conversation.add_prompt("hi")
    add_step(conversation, 1, "x" * 1000)
    assert not await fit(window(8000), conversation, summarize)
    assert conversation.visible == conversation.messages


async def test_old_results_go_first() -> None:
    conversation, summarize = Conversation(), Summarizer()
    conversation.add_prompt("hi")
    for i in range(6):
        add_step(conversation, i, f"{i}" * 4000)
    everything = conversation.messages
    assert await fit(window(8000), conversation, summarize)  # about 18,000 characters
    assert summarize.given == []
    shown = str(conversation.visible)
    assert "0000" not in shown
    assert "5555" in shown
    assert conversation.messages == everything  # what gets saved never changes
    check_valid(conversation)


async def test_then_the_start_is_summarized() -> None:
    conversation, summarize = Conversation(), Summarizer()
    conversation.add_prompt("the original request")
    for i in range(60):
        add_step(conversation, i, f"result {i} " * 50)
    assert await fit(window(4000), conversation, summarize)
    assert len(summarize.given) == 1
    assert "the original request" in summarize.given[0]
    roles = [message.role for message in conversation.visible]
    assert roles[:3] == ["user", "assistant", "user"]
    # Not as the user's words, because it can repeat things from files.
    assert conversation.visible[1].content == "SUMMARY"
    assert conversation.visible[2].content == "the original request"
    assert "step 59" in str(conversation.visible)
    check_valid(conversation)


async def test_summaries_build_on_each_other() -> None:
    conversation, summarize = Conversation(), Summarizer("FIRST")
    conversation.add_prompt("hi")
    for i in range(60):
        add_step(conversation, i, f"{i} " * 200)
    await fit(window(4000), conversation, summarize)
    summarize.summary = "SECOND"
    for i in range(60, 120):
        add_step(conversation, i, f"{i} " * 200)
    await fit(window(4000), conversation, summarize)
    assert "FIRST" in summarize.given[1]
    assert "FIRST" not in str(conversation.visible)
    check_valid(conversation)


@pytest.mark.parametrize("tokens", [1000, 3000, 8000, 32_000])
async def test_stays_small_through_a_long_task(tokens: int) -> None:
    conversation, summarize, size = Conversation(), Summarizer("S" * 50_000), window(tokens)
    conversation.add_prompt("hi")
    for i in range(100):
        add_step(conversation, i, "x" * 20_000)
        await fit(size, conversation, summarize)
        # At three characters a token, and leaving room for an answer.
        assert chars(tuple(conversation.visible)) <= max(2500, tokens * 3 * 0.75)
        check_valid(conversation)
    # Each costs a call to the model. Tiny windows can't avoid more.
    assert len(summarize.given) <= (30 if tokens >= 8000 else 50)


async def test_a_new_prompt_is_kept_whole() -> None:
    conversation, summarize = Conversation(), Summarizer()
    for i in range(30):
        conversation.add_prompt(f"question {i} " * 30)
        conversation.add_response(
            ModelResponse(text="answer " * 50, finish_reason=FinishReason.STOP)
        )
    conversation.add_prompt("the newest question")
    await fit(window(3000), conversation, summarize)
    assert conversation.visible[-1] == UserMessage(content="the newest question")
    check_valid(conversation)


async def test_empty_summary() -> None:
    conversation = Conversation()
    conversation.add_prompt("hi")
    for i in range(60):
        add_step(conversation, i, "x" * 300)
    await fit(window(2000), conversation, Summarizer(" "))
    assert conversation.visible[1].content == NO_SUMMARY


async def test_learns_how_big_tokens_are() -> None:
    conversation, summarize, size = Conversation(), Summarizer(), window(8000)
    conversation.add_prompt("hi")
    for i in range(4):
        add_step(conversation, i, "x" * 4000)
    assert not await fit(size, conversation, summarize)
    size.prepare(conversation.visible)
    size.learn(TokenUsage(input_tokens=16_000, output_tokens=1))  # far more than estimated
    assert await fit(size, conversation, summarize)


async def test_shrinking() -> None:
    conversation, summarize, size = Conversation(), Summarizer(), window(100_000)
    conversation.add_prompt("hi")
    for i in range(4):
        add_step(conversation, i, "x" * 4000)
    before = chars(tuple(conversation.visible))
    size.prepare(conversation.visible)
    size.shrink()
    assert await fit(size, conversation, summarize)
    assert chars(tuple(conversation.visible)) < before * 0.7
