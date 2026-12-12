import asyncio
import sqlite3
from pathlib import Path

import pytest
from derrick_engine.contracts import ExecutionResult, ExecutionStatus
from derrick_engine.storage import (
    AuditDecision,
    AuditEntry,
    AuditLog,
    Database,
    StorageError,
    data_dir,
)

pytestmark = pytest.mark.anyio


def entry(arguments: str = "{}") -> AuditEntry:
    return AuditEntry(
        task_id="t",
        session_id="s",
        origin="cli",
        tool="read_file",
        arguments=arguments,
        decision=AuditDecision.ALLOWED,
        decided_by="rule",
    )


RESULT = ExecutionResult(
    call_id="c",
    tool_name="read_file",
    status=ExecutionStatus.ERROR,
    error="no such file",
    output="private",
    duration_seconds=1.5,
)


class TestDatabase:
    async def test_only_the_user_can_read_it(self) -> None:
        async with await Database.open():
            path = data_dir() / "derrick.db"
            assert path.parent.stat().st_mode & 0o777 == 0o700
            files = list(path.parent.iterdir())
            assert files
            assert {file.stat().st_mode & 0o777 for file in files} == {0o600}

    async def test_data_survives(self, tmp_path: Path) -> None:
        first = entry()
        async with await Database.open(tmp_path / "db") as database:
            await AuditLog(database).record_decision(first)
        async with await Database.open(tmp_path / "db") as database:
            assert await AuditLog(database).entries("t") == [first]

    async def test_newer_database_is_refused(self, tmp_path: Path) -> None:
        connection = sqlite3.connect(tmp_path / "db")
        connection.execute("PRAGMA user_version = 99")
        connection.close()
        with pytest.raises(StorageError, match="newer version of Derrick"):
            await Database.open(tmp_path / "db")

    async def test_file_that_is_not_a_database(self, tmp_path: Path) -> None:
        (tmp_path / "db").write_text("hello " * 1000)
        with pytest.raises(StorageError, match="is damaged"):
            await Database.open(tmp_path / "db")

    async def test_two_writers(self, tmp_path: Path) -> None:
        async with (
            await Database.open(tmp_path / "db") as one,
            await Database.open(tmp_path / "db") as two,
        ):
            logs = [AuditLog(one), AuditLog(two)]
            await asyncio.gather(*(logs[i % 2].record_decision(entry()) for i in range(50)))
            assert len(await logs[0].entries("t")) == 50


class TestAuditLog:
    async def test_result_is_added(self, tmp_path: Path) -> None:
        async with await Database.open(tmp_path / "db") as database:
            log, recorded = AuditLog(database), entry()
            await log.record_decision(recorded)
            assert (await log.entries("t"))[0].status is None
            await log.record_result(recorded.id, RESULT)
            (found,) = await log.entries("t")
        assert (found.status, found.error, found.duration_seconds) == ("error", "no such file", 1.5)

    async def test_output_is_not_recorded(self, tmp_path: Path) -> None:
        async with await Database.open(tmp_path / "db") as database:
            log, recorded = AuditLog(database), entry()
            await log.record_decision(recorded)
            await log.record_result(recorded.id, RESULT)
        assert b"private" not in (tmp_path / "db").read_bytes()

    async def test_long_arguments_are_cut(self, tmp_path: Path) -> None:
        async with await Database.open(tmp_path / "db") as database:
            await AuditLog(database).record_decision(entry("x" * 9999))
            assert len((await AuditLog(database).entries("t"))[0].arguments) == 4000
