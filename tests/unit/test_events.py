import asyncio

import pytest
from derrick_engine.contracts import (
    AgentEvent,
    TaskCancelled,
    TextDelta,
    ToolExecutionProgress,
)
from derrick_engine.events import EventBus

pytestmark = pytest.mark.anyio


def text(sequence: int, content: str, task: str = "t") -> TextDelta:
    return TextDelta(task_id=task, sequence=sequence, text=content)


def progress(sequence: int, output: str, call: str = "c") -> ToolExecutionProgress:
    return ToolExecutionProgress(task_id="t", sequence=sequence, call_id=call, output=output)


END = TaskCancelled(task_id="t", sequence=99)


async def deliver(*events: AgentEvent) -> list[AgentEvent]:
    """Publish events to a reader that is too slow to read any until the end."""
    bus = EventBus()
    with bus.subscribe() as subscription:
        for event in events:
            bus.publish(event)
        bus.close()
        return [event async for event in subscription]


async def test_every_subscriber_gets_every_event() -> None:
    bus = EventBus()
    with bus.subscribe() as first, bus.subscribe() as second:
        bus.publish(END)
        assert await anext(first) == await anext(second) == END


async def test_reader_waits_for_events() -> None:
    bus = EventBus()
    with bus.subscribe() as subscription:
        reader = asyncio.ensure_future(anext(subscription))
        await asyncio.sleep(0)
        assert not reader.done()
        bus.publish(END)
        assert await asyncio.wait_for(reader, 1) == END


async def test_closing_wakes_a_waiting_reader() -> None:
    bus = EventBus()
    with bus.subscribe() as subscription:
        reader = asyncio.ensure_future(anext(subscription))
        await asyncio.sleep(0)
        bus.close()
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(reader, 1)


async def test_subscribing_after_closing_ends_at_once() -> None:
    bus = EventBus()
    bus.close()
    assert [event async for event in bus.subscribe()] == []


async def test_leaving_stops_delivery() -> None:
    bus = EventBus()
    with bus.subscribe() as subscription:
        pass
    bus.publish(END)
    assert [event async for event in subscription] == []


async def test_waiting_text_is_merged() -> None:
    (merged, end) = await deliver(text(0, "a"), text(1, "b"), text(2, "c"), END)
    assert isinstance(merged, TextDelta)
    assert (merged.text, merged.sequence, end) == ("abc", 2, END)


async def test_waiting_progress_is_merged() -> None:
    (merged,) = await deliver(progress(0, "a"), progress(1, "b"))
    assert isinstance(merged, ToolExecutionProgress)
    assert merged.output == "ab"


@pytest.mark.parametrize(
    "events",
    [
        (text(0, "a"), END, text(1, "b")),
        (text(0, "a", "t1"), text(0, "b", "t2")),
        (progress(0, "a", "c1"), progress(1, "b", "c2")),
        (text(0, "a"), progress(1, "b")),
        (END, END),
    ],
)
async def test_different_events_are_not_merged(events: tuple[AgentEvent, ...]) -> None:
    assert await deliver(*events) == list(events)
