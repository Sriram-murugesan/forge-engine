"""Conversations in the database."""

import logging
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, TypeAdapter, ValidationError
from sqlalchemy import Column, Integer, Select, String, Table, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from derrick_engine.contracts import Contract, Message, TaskOrigin, utc_now
from derrick_engine.storage import Database, metadata

logger = logging.getLogger(__name__)

MAX_TITLE = 80
_CHANGED = "the conversation was changed by another Derrick process, so this was not saved"

_sessions = Table(
    "sessions",
    metadata,
    Column("id", String, primary_key=True),
    Column("title", String, nullable=False),
    Column("origin", String, nullable=False),
    Column("workspace", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False, index=True),
)
_messages = Table(
    "messages",
    metadata,
    Column("session_id", String, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("data", String, nullable=False),
)
_MESSAGE: TypeAdapter[Message] = TypeAdapter(Message)


class SessionError(Exception):
    """A session cannot be used. The message is safe to show."""


class SessionInfo(Contract):
    id: str
    title: str
    """The start of the first prompt."""
    workspace: Path | None
    updated_at: AwareDatetime


class SessionStore:
    """Sessions belong to one kind of interface.

    Otherwise a conversation that a web page influenced could continue in the terminal.
    """

    def __init__(self, database: Database, origin: TaskOrigin) -> None:
        self._engine = database.engine
        self._origin = origin.value

    async def list(self, limit: int = 20) -> Sequence[SessionInfo]:
        """The most recent sessions, newest first."""
        query = (
            select(_sessions)
            .where(_sessions.c.origin == self._origin)
            .order_by(_sessions.c.updated_at.desc())
            .limit(limit)
        )
        return await self._find(query)

    async def latest(self, workspace: Path | None) -> SessionInfo | None:
        """The most recent session in a workspace."""
        query = (
            select(_sessions)
            .where(_sessions.c.origin == self._origin)
            .where(_sessions.c.workspace == (str(workspace) if workspace else None))
            .order_by(_sessions.c.updated_at.desc())
            .limit(1)
        )
        found = await self._find(query)
        return found[0] if found else None

    async def get(self, id_start: str) -> SessionInfo:
        """Find a session by its ID, or enough of the start of it to be unique."""
        query = select(_sessions).where(
            _sessions.c.origin == self._origin,
            _sessions.c.id.startswith(id_start, autoescape=True),
        )
        found = await self._find(query.limit(2))
        if not found or not id_start:
            raise SessionError(f"there is no session {id_start!r}")
        if len(found) > 1:
            raise SessionError(f"more than one session starts with {id_start!r}")
        return found[0]

    async def delete(self, session_id: str) -> None:
        try:
            async with self._engine.begin() as connection:
                for table, column in ((_messages, "session_id"), (_sessions, "id")):
                    await connection.execute(delete(table).where(table.c[column] == session_id))
        except SQLAlchemyError as exc:
            raise SessionError(f"cannot delete the session: {type(exc).__name__}") from None

    async def load(self, session_id: str) -> Sequence[Message]:
        """A session's messages, or none if it hasn't been saved."""
        owner = select(_sessions.c.origin).where(_sessions.c.id == session_id)
        query = (
            select(_messages.c.data)
            .where(_messages.c.session_id == session_id)
            .order_by(_messages.c.position)
        )
        try:
            async with self._engine.connect() as connection:
                origin = await connection.scalar(owner)
                rows = (await connection.scalars(query)).all()
            if origin not in (None, self._origin):
                raise SessionError("that session belongs to a different interface")
            return [_MESSAGE.validate_json(row) for row in rows]
        except ValidationError:
            raise SessionError("the saved conversation cannot be read") from None
        except SQLAlchemyError as exc:
            raise SessionError(f"cannot load the conversation: {type(exc).__name__}") from None

    async def append(
        self,
        session_id: str,
        messages: Sequence[Message],
        *,
        position: int,
        workspace: Path | None,
    ) -> None:
        """Add messages, expecting that `position` have been saved already."""
        now = utc_now().isoformat()
        title = " ".join(messages[0].content.split())[:MAX_TITLE] if messages else ""
        rows = [
            {"session_id": session_id, "position": i, "data": message.model_dump_json()}
            for i, message in enumerate(messages, position)
        ]
        saved = select(func.count()).where(_messages.c.session_id == session_id)
        try:
            async with self._engine.begin() as connection:
                if position == 0:
                    await connection.execute(
                        insert(_sessions).values(
                            id=session_id,
                            title=title,
                            origin=self._origin,
                            workspace=str(workspace) if workspace else None,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                else:
                    change = update(_sessions).where(_sessions.c.id == session_id)
                    await connection.execute(change.values(updated_at=now))
                # The primary key catches another process adding the same positions.
                if await connection.scalar(saved) != position:
                    raise SessionError(_CHANGED)
                await connection.execute(insert(_messages), rows)
        except SQLAlchemyError as exc:
            logger.warning("Saving a session failed: %s", type(exc).__name__)
            message = (
                _CHANGED if isinstance(exc, IntegrityError) else "cannot save the conversation"
            )
            raise SessionError(message) from None

    async def _find(self, query: Select[Any]) -> Sequence[SessionInfo]:
        try:
            async with self._engine.connect() as connection:
                rows = (await connection.execute(query)).mappings().all()
        except SQLAlchemyError as exc:
            raise SessionError(f"cannot read sessions: {type(exc).__name__}") from None
        return [
            SessionInfo(
                id=row["id"],
                title=row["title"],
                workspace=Path(row["workspace"]) if row["workspace"] else None,
                updated_at=datetime.fromisoformat(row["updated_at"]),
            )
            for row in rows
        ]
