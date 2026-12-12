import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from derrick_engine.context import Conversation
from derrick_engine.contracts import (
    AssistantMessage,
    CancelTask,
    FailureReason,
    Message,
    ProviderError,
    ProviderErrorKind,
    TaskCancelled,
    TaskCompleted,
    TaskFailed,
    TaskOrigin,
    TextDelta,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from derrick_engine.instructions import InstructionApprovals
from derrick_engine.sessions import SessionError, SessionStore
from derrick_engine.storage import Database
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy import text

from tests.integration.test_runtime import Harness, calls, failure, forever, says

pytestmark = pytest.mark.anyio

HELLO: list[Message] = [UserMessage(content="hello"), AssistantMessage(content="hi")]
MORE: list[Message] = [UserMessage(content="more"), AssistantMessage(content="ok")]


@pytest.fixture
async def database(anyio_backend: str, tmp_path: Path) -> AsyncGenerator[Database, None]:
    async with await Database.open(tmp_path / "db") as database:
        yield database


@pytest.fixture
def store(database: Database) -> SessionStore:
    return SessionStore(database, TaskOrigin.CLI)


class TestStore:
    async def test_saving_and_loading(self, store: SessionStore) -> None:
        call = ToolCall(id="c", name="t", arguments_json="{")
        messages = [
            *HELLO,
            AssistantMessage(tool_calls=(call,)),
            ToolMessage(tool_call_id="c", content="\x00 ünï"),
        ]
        await store.append("s", messages, position=0, workspace=Path("/w"))
        await store.append("s", MORE, position=4, workspace=Path("/w"))
        assert await store.load("s") == [*messages, *MORE]
        assert await store.load("unknown") == []

    async def test_list_is_newest_first(self, store: SessionStore) -> None:
        for name in ("one", "two", "three"):
            await store.append(
                name, [UserMessage(content=f"{name}\n  and more")], position=0, workspace=None
            )
        await store.append("one", MORE, position=1, workspace=None)
        listed = await store.list()
        assert [(s.id, s.title) for s in listed] == [
            ("one", "one and more"),
            ("three", "three and more"),
            ("two", "two and more"),
        ]

    async def test_latest_is_for_one_workspace(self, store: SessionStore) -> None:
        await store.append("a", HELLO, position=0, workspace=Path("/a"))
        await store.append("none", HELLO, position=0, workspace=None)
        await store.append("b", HELLO, position=0, workspace=Path("/b"))
        for workspace, expected in ((Path("/a"), "a"), (None, "none")):
            found = await store.latest(workspace)
            assert found is not None
            assert found.id == expected
        assert await store.latest(Path("/c")) is None

    async def test_finding_by_the_start_of_an_id(self, store: SessionStore) -> None:
        for name in ("abc1", "abd2"):
            await store.append(name, HELLO, position=0, workspace=None)
        assert (await store.get("abc")).id == "abc1"
        for start in ("ab", "x", "", "%", "abc_"):
            with pytest.raises(SessionError):
                await store.get(start)

    async def test_deleting(self, store: SessionStore) -> None:
        await store.append("a", HELLO, position=0, workspace=None)
        await store.append("b", HELLO, position=0, workspace=None)
        await store.delete("a")
        assert await store.load("a") == []
        assert [s.id for s in await store.list()] == ["b"]

    async def test_two_processes_cannot_mix_up_a_conversation(self, store: SessionStore) -> None:
        await store.append("s", HELLO, position=0, workspace=None)
        for position in (0, 1, 3):
            with pytest.raises(SessionError, match="another"):
                await store.append("s", MORE, position=position, workspace=None)
        assert await store.load("s") == HELLO

    async def test_interfaces_cannot_see_each_others(
        self, store: SessionStore, database: Database
    ) -> None:
        await store.append("s", HELLO, position=0, workspace=None)
        browser = SessionStore(database, TaskOrigin.BROWSER)
        assert await browser.list() == []
        assert await browser.latest(None) is None
        for attempt in (browser.get("s"), browser.load("s")):
            with pytest.raises(SessionError):
                await attempt


class TestRuntime:
    async def test_conversation_continues(self, tmp_path: Path, store: SessionStore) -> None:
        first = Harness(tmp_path, calls("ok"), says("one"), sessions=store)
        await first.run("start")
        second = Harness(tmp_path, says("two"), sessions=store)
        await second.run("continue")
        roles = [message.role for message in second.model.requests[0].messages]
        assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
        assert len(await store.load("s")) == 6

    async def test_cancelled_task_is_saved(self, tmp_path: Path, store: SessionStore) -> None:
        harness = Harness(tmp_path, calls("ok"), forever, sessions=store)
        events = await harness.run(on=harness.cancel_when(TextDelta))
        assert isinstance(events[-1], TaskCancelled)
        roles = [message.role for message in await store.load("s")]
        assert roles == ["user", "assistant", "tool"]

    async def test_failed_prompt_is_not_saved(self, tmp_path: Path, store: SessionStore) -> None:
        harness = Harness(tmp_path, RuntimeError("boom"), sessions=store)
        await harness.run()
        assert await store.load("s") == []

    async def test_saved_during_the_task(self, tmp_path: Path, store: SessionStore) -> None:
        harness = Harness(tmp_path, calls("ok"), forever, sessions=store)
        seen: list[int] = []

        async def look() -> None:
            seen.append(len(await store.load("s")))
            harness.cancel_when(TextDelta)(event)

        with harness.runtime.subscribe() as subscription:
            harness.start()
            async with asyncio.timeout(5):
                async for event in subscription:
                    if isinstance(event, TextDelta):
                        await look()
                    if isinstance(event, TaskCancelled):
                        break
        assert seen == [3]

    async def test_conflict_is_reported(self, tmp_path: Path, store: SessionStore) -> None:
        one = Harness(tmp_path, says("a"), says("b"), sessions=store)
        two = Harness(tmp_path, says("c"), sessions=store)
        await one.run()
        await two.run()
        events = await one.run()
        assert failure(events) is FailureReason.SESSION

    async def test_closing_immediately_still_saves(
        self, tmp_path: Path, store: SessionStore
    ) -> None:
        harness = Harness(tmp_path, calls("ok"), forever, sessions=store)
        with harness.runtime.subscribe() as subscription:
            harness.start()
            async with asyncio.timeout(5):
                async for event in subscription:
                    if isinstance(event, TextDelta):
                        break
        await harness.runtime.aclose()
        assert len(await store.load("s")) == 3

    async def test_stopping_twice_still_saves(
        self, tmp_path: Path, store: SessionStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        append, started = store.append, asyncio.Event()

        async def slowly(*args: Any, **options: Any) -> None:
            started.set()
            await asyncio.sleep(0.2)
            await append(*args, **options)

        monkeypatch.setattr(store, "append", slowly)
        harness = Harness(tmp_path, calls("ok"), forever, sessions=store)
        task_id = harness.start()
        async with asyncio.timeout(5):
            await started.wait()
            harness.runtime.send(CancelTask(task_id=task_id))
            await asyncio.sleep(0.05)
            await harness.runtime.aclose()
        assert len(await store.load("s")) == 3


class TestInterruptedConversation:
    def test_unanswered_calls_are_answered(self) -> None:
        call = ToolCall(id="c", name="t", arguments_json="{}")
        conversation = Conversation([*HELLO, AssistantMessage(tool_calls=(call,))])
        assert isinstance(conversation.messages[-1], ToolMessage)

    def test_call_ids_stay_unique(self) -> None:
        call = ToolCall(id="c", name="t", arguments_json="{}")
        saved: list[Message] = [
            AssistantMessage(tool_calls=(call,)),
            ToolMessage(tool_call_id="c", content=""),
        ]
        response = calls("ok").model_copy(update={"tool_calls": (call,)})
        (new,) = Conversation(saved).add_response(response)
        assert new.id != "c"


class TestApprovals:
    async def test_cover_one_text_in_one_workspace(
        self, database: Database, tmp_path: Path
    ) -> None:
        approvals = await InstructionApprovals.load(database)
        assert not approvals.is_approved(tmp_path, "text")
        await approvals.approve(tmp_path, "old")
        await approvals.approve(tmp_path, "text")
        for source in (approvals, await InstructionApprovals.load(database)):
            assert source.is_approved(tmp_path, "text")
            assert not source.is_approved(tmp_path, "text2")
            assert not source.is_approved(tmp_path, "old")
            assert not source.is_approved(tmp_path / "other", "text")


class TestProviderFailures:
    """A model call can fail after tools have run. They must not run again, nor be lost."""

    async def test_retrying_the_model_does_not_run_tools_again(
        self, tmp_path: Path, store: SessionStore
    ) -> None:
        down = ProviderError(ProviderErrorKind.UNAVAILABLE, "down")
        harness = Harness(
            tmp_path, calls("ok"), down, down, says("done"), attempts=3, sessions=store
        )
        events = await harness.run()
        assert isinstance(events[-1], TaskCompleted)
        assert harness.tools.ran == ["ok"]
        assert len(harness.model.requests) == 4

    async def test_work_is_kept_and_can_be_continued(
        self, tmp_path: Path, store: SessionStore
    ) -> None:
        used_up = ProviderError(ProviderErrorKind.QUOTA_EXHAUSTED, "p: HTTP 402")
        first = Harness(tmp_path, calls("ok"), used_up, says("never"), attempts=3, sessions=store)
        events = await first.run("start")
        assert isinstance(events[-1], TaskFailed)
        assert events[-1].provider_error is ProviderErrorKind.QUOTA_EXHAUSTED
        assert len(first.model.requests) == 2  # not retried
        assert [message.role for message in await store.load("s")] == ["user", "assistant", "tool"]

        second = Harness(tmp_path, says("carried on"), sessions=store)
        events = await second.run("go on")
        assert isinstance(events[-1], TaskCompleted)
        assert second.tools.ran == []
        roles = [message.role for message in second.model.requests[0].messages]
        assert roles == ["system", "user", "assistant", "tool", "user"]

    async def test_continuing_after_an_unanswered_prompt(
        self, tmp_path: Path, store: SessionStore
    ) -> None:
        """Version 0.1 saved prompts before their answer. Nothing new may be lost after one."""
        old = [UserMessage(content="fix it"), UserMessage(content="never answered")]
        await store.append(
            "s", [*old[:1], AssistantMessage(content="Fixed.")], position=0, workspace=None
        )
        await store.append("s", old[1:], position=2, workspace=None)

        harness = Harness(tmp_path, says("Hello again"), sessions=store)
        assert isinstance((await harness.run("and now?"))[-1], TaskCompleted)
        sent = [message.content for message in harness.model.requests[0].messages[1:]]
        assert sent == ["fix it", "Fixed.", "and now?"]
        saved = [message.content for message in await store.load("s")]
        assert saved == ["fix it", "Fixed.", "never answered", "and now?", "Hello again"]

    async def test_saving_can_fail_without_losing_what_was_saved(
        self, tmp_path: Path, store: SessionStore, database: Database
    ) -> None:
        """Such as when the disk is full. SQLite reports it like this when a database can't grow."""
        await Harness(tmp_path, says("one"), sessions=store).run("first")
        async with database.engine.begin() as connection:
            pages = await connection.scalar(text("PRAGMA page_count"))

        # The limit is kept by each connection, and some versions of SQLAlchemy open a new one
        # each time.
        def full(connection: Any, _: object) -> None:
            connection.execute(f"PRAGMA max_page_count = {pages}")

        sqlalchemy_event.listen(database.engine.sync_engine, "connect", full)
        await database.engine.dispose()
        events = await Harness(tmp_path, says("x" * 100_000), sessions=store).run("second")
        assert failure(events) is FailureReason.SESSION
        assert "cannot save" in str(events[-1])
        assert [message.content for message in await store.load("s")] == ["first", "one"]
