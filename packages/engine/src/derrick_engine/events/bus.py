"""Sends each event to every subscriber."""

import asyncio
from collections import deque
from typing import Self

from derrick_engine.contracts import AgentEvent, TextDelta, ToolExecutionProgress


class EventBus:
    """Publishing never waits, so a slow interface cannot hold up a task.

    Must be used from one event loop.
    """

    def __init__(self) -> None:
        self._subscriptions: set[Subscription] = set()
        self._closed = False

    def publish(self, event: AgentEvent) -> None:
        for subscription in self._subscriptions:
            subscription._add(event)

    def subscribe(self) -> "Subscription":
        """Receive every event from now on."""
        subscription = Subscription(self)
        if self._closed:
            subscription._end()
        else:
            self._subscriptions.add(subscription)
        return subscription

    def close(self) -> None:
        """End every subscription, once it has delivered what it already has."""
        self._closed = True
        for subscription in tuple(self._subscriptions):
            subscription._end()

    def _remove(self, subscription: "Subscription") -> None:
        self._subscriptions.discard(subscription)


class Subscription:
    """An async iterator of events, for one reader.

    Events wait here until read. Text that piles up is merged into one event, so a slow
    reader falls behind without being flooded, and nothing is lost.
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._events: deque[AgentEvent] = deque()
        self._changed = asyncio.Event()
        self._ended = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._end()

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> AgentEvent:
        while not self._events:
            if self._ended:
                raise StopAsyncIteration
            self._changed.clear()
            await self._changed.wait()
        return self._events.popleft()

    def _add(self, event: AgentEvent) -> None:
        if self._events and (merged := _merge(self._events[-1], event)):
            self._events[-1] = merged
        else:
            self._events.append(event)
        self._changed.set()

    def _end(self) -> None:
        self._ended = True
        self._bus._remove(self)
        self._changed.set()


def _merge(old: AgentEvent, new: AgentEvent) -> AgentEvent | None:
    if old.task_id != new.task_id:
        return None
    if isinstance(old, TextDelta) and isinstance(new, TextDelta):
        return new.model_copy(update={"text": old.text + new.text})
    if (
        isinstance(old, ToolExecutionProgress)
        and isinstance(new, ToolExecutionProgress)
        and old.call_id == new.call_id
    ):
        return new.model_copy(update={"output": old.output + new.output})
    return None
