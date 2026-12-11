"""Tasks that are too long for the model."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from pathlib import Path

import pytest
from derrick_engine.config import RetrySettings
from derrick_engine.contracts import (
    AgentEvent,
    ContextShortened,
    FinishReason,
    ModelCapabilities,
    ModelRef,
    ModelRequest,
    ModelResponse,
    ModelResponseCompleted,
    ModelStreamItem,
    ProviderError,
    ProviderErrorKind,
    StartTask,
    TaskCompleted,
    TaskFailed,
    TaskOrigin,
    ToolCall,
    ToolCallContext,
)
from derrick_engine.providers import ModelRouter
from derrick_engine.runtime import AgentRuntime
from derrick_engine.sessions import SessionStore
from derrick_engine.storage import Database

from tests.integration.test_runtime import FakeTools, success

pytestmark = pytest.mark.anyio


class SmallModel:
    """Uses a tool `steps` times, and refuses anything too long, like a real provider."""

    name = "small"

    def __init__(self, steps: int, *, limit: int, says: int | None) -> None:
        self.steps = steps
        self.limit = limit
        self.says = says
        self.refusals = 0
        self.summaries = 0
        self.can_summarize = True

    async def list_models(self) -> Sequence[str]:
        return ()

    async def capabilities(self, model: str) -> ModelCapabilities:
        return ModelCapabilities(tool_calling=True, context_window=self.says)

    async def stream(self, request: ModelRequest) -> AsyncGenerator[ModelStreamItem, None]:
        if sum(len(m.content) for m in request.messages) / 4 > self.limit:
            self.refusals += 1
            raise ProviderError(ProviderErrorKind.CONTEXT_TOO_LONG, "too long")
        if not request.tools:
            self.summaries += 1
            if not self.can_summarize:
                raise ProviderError(ProviderErrorKind.UNAVAILABLE, "no")
            response = ModelResponse(text="a summary", finish_reason=FinishReason.STOP)
        elif self.steps:
            self.steps -= 1
            call = ToolCall(id="c", name="big", arguments_json="{}")
            response = ModelResponse(tool_calls=(call,), finish_reason=FinishReason.TOOL_CALLS)
        else:
            response = ModelResponse(text="finished", finish_reason=FinishReason.STOP)
        yield ModelResponseCompleted(response=response)

    async def aclose(self) -> None: ...


async def run(model: SmallModel, tmp_path: Path) -> list[AgentEvent]:
    async def big(call: ToolCall, context: ToolCallContext):  # type: ignore[no-untyped-def]
        return success(call, "word " * 3000)

    events: list[AgentEvent] = []
    async with await Database.open(tmp_path / "x.db") as database:
        store = SessionStore(database, TaskOrigin.CLI)
        async with AgentRuntime(
            models=ModelRouter([model], retry=RetrySettings(max_attempts=1)),
            tools=FakeTools({"big": big}),
            origin=TaskOrigin.CLI,
            sessions=store,
            user_directory=tmp_path,
        ) as runtime:
            with runtime.subscribe() as subscription:
                runtime.send(
                    StartTask(
                        request_id="r",
                        session_id="s",
                        prompt="go",
                        model=ModelRef(provider="small", model="m"),
                    )
                )
                async with asyncio.timeout(20):
                    async for event in subscription:
                        events.append(event)
                        if isinstance(event, (TaskCompleted, TaskFailed)):
                            break
        # All of it is saved, whatever the model was shown.
        saved = await store.load("s")
        assert sum(m.role == "tool" and len(m.content) >= 15_000 for m in saved) == sum(
            m.role == "tool" for m in saved
        )
    return events


@pytest.mark.parametrize("limit", [4000, 8000, 32_000])
async def test_keeps_going(tmp_path: Path, limit: int) -> None:
    model = SmallModel(40, limit=limit, says=limit)
    events = await run(model, tmp_path)
    assert isinstance(events[-1], TaskCompleted)
    assert model.refusals == 0
    assert any(isinstance(event, ContextShortened) for event in events)
    assert model.summaries <= 20


@pytest.mark.parametrize("says", [None, 200_000])
async def test_model_takes_less_than_it_says(tmp_path: Path, says: int | None) -> None:
    model = SmallModel(40, limit=6000, says=says)
    events = await run(model, tmp_path)
    assert isinstance(events[-1], TaskCompleted)
    assert 0 < model.refusals <= 3


async def test_no_summary_is_not_the_end(tmp_path: Path) -> None:
    model = SmallModel(40, limit=8000, says=8000)
    model.can_summarize = False
    assert isinstance((await run(model, tmp_path))[-1], TaskCompleted)


async def test_gives_up_in_the_end(tmp_path: Path) -> None:
    model = SmallModel(5, limit=10, says=None)
    events = await run(model, tmp_path)
    assert isinstance(events[-1], TaskFailed)
    assert model.refusals == 4
