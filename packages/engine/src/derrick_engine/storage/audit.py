"""A record of every tool call."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, Field
from sqlalchemy import Column, Float, Select, String, Table, insert, select, update

from derrick_engine.contracts import Contract, ExecutionResult, new_id, utc_now
from derrick_engine.storage.database import Database, metadata

MAX_ARGUMENTS = 4000

_audit = Table(
    "audit",
    metadata,
    Column("id", String, primary_key=True),
    Column("time", String, nullable=False, index=True),
    Column("task_id", String, nullable=False, index=True),
    Column("session_id", String, nullable=False),
    Column("origin", String, nullable=False),
    Column("tool", String, nullable=False),
    Column("arguments", String, nullable=False),
    Column("decision", String, nullable=False),
    Column("decided_by", String, nullable=False),
    Column("status", String),
    Column("error", String),
    Column("duration_seconds", Float),
)


class AuditDecision(StrEnum):
    ALLOWED = "allowed"
    DENIED = "denied"
    INVALID = "invalid"
    """The call made no sense, so there was nothing to decide."""


class AuditEntry(Contract):
    id: str = Field(default_factory=new_id)
    time: AwareDatetime = Field(default_factory=utc_now)
    task_id: str
    session_id: str
    origin: str
    tool: str
    arguments: str
    """What the model sent. Long ones are cut short."""
    decision: AuditDecision
    decided_by: str
    status: str | None = None
    """None if the call hasn't finished, or Derrick was stopped before it did."""
    error: str | None = None
    duration_seconds: float | None = None


class AuditLog:
    """Tools' output is not recorded, only what they were asked to do."""

    def __init__(self, database: Database) -> None:
        self._engine = database.engine

    async def record_decision(self, entry: AuditEntry) -> None:
        values = entry.model_dump()
        values["time"] = entry.time.isoformat()
        values["arguments"] = entry.arguments[:MAX_ARGUMENTS]
        async with self._engine.begin() as connection:
            await connection.execute(insert(_audit).values(values))

    async def record_result(self, entry_id: str, result: ExecutionResult) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                update(_audit)
                .where(_audit.c.id == entry_id)
                .values(
                    status=result.status.value,
                    error=result.error,
                    duration_seconds=result.duration_seconds,
                )
            )

    async def entries(self, task_id: str) -> list[AuditEntry]:
        """A task's entries, oldest first."""
        query = select(_audit).where(_audit.c.task_id == task_id).order_by(_audit.c.time)
        return await self._select(query)

    async def recent(self, limit: int, session: str | None = None) -> list[AuditEntry]:
        """The latest entries, oldest first. `session` may be the start of a session's ID."""
        query = select(_audit).order_by(_audit.c.time.desc(), _audit.c.id).limit(limit)
        if session is not None:
            query = query.where(_audit.c.session_id.startswith(session, autoescape=True))
        return list(reversed(await self._select(query)))

    async def _select(self, query: Select[Any]) -> list[AuditEntry]:
        async with self._engine.connect() as connection:
            rows = (await connection.execute(query)).mappings().all()
        return [
            AuditEntry.model_validate({**row, "time": datetime.fromisoformat(row["time"])})
            for row in rows
        ]
