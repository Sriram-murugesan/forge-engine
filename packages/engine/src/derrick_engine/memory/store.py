"""Facts about a workspace, in the database."""

from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import Column, String, Table, delete, insert, select
from sqlalchemy.exc import SQLAlchemyError

from derrick_engine.contracts import Contract, new_id, utc_now
from derrick_engine.sandbox import remove_secrets
from derrick_engine.storage import Database, metadata

# Every one is sent with every request, so there can't be many.
MAX_LENGTH = 500
MAX_MEMORIES = 50

_memories = Table(
    "memories",
    metadata,
    Column("id", String, primary_key=True),
    Column("workspace", String, nullable=False, index=True),
    Column("text", String, nullable=False),
    Column("created_at", String, nullable=False),
)


class MemoryProblem(Exception):  # noqa: N818 - MemoryError is a built-in
    """Something cannot be remembered. The message is safe to show."""


class Memory(Contract):
    id: str
    text: str


class MemoryStore:
    """The model obeys memories, so the user must have written or approved each one."""

    def __init__(self, database: Database) -> None:
        self._engine = database.engine

    async def list(self, workspace: Path) -> Sequence[Memory]:
        """What is remembered about a workspace, oldest first."""
        query = (
            select(_memories.c.id, _memories.c.text)
            .where(_memories.c.workspace == _key(workspace))
            .order_by(_memories.c.created_at)
        )
        try:
            async with self._engine.connect() as connection:
                rows = (await connection.execute(query)).all()
        except SQLAlchemyError as exc:
            raise MemoryProblem(f"cannot read memories: {type(exc).__name__}") from None
        return [Memory(id=row.id, text=row.text) for row in rows]

    async def add(self, workspace: Path, text: str) -> None:
        text = " ".join(text.split())  # one line, so that it can't look like a new section
        if not text:
            raise MemoryProblem("there is nothing to remember")
        if len(text) > MAX_LENGTH:
            raise MemoryProblem(f"that is longer than {MAX_LENGTH} characters")
        if remove_secrets(text) != text:
            raise MemoryProblem("that looks like it contains a secret")
        existing = await self.list(workspace)
        if any(memory.text == text for memory in existing):
            return
        if len(existing) >= MAX_MEMORIES:
            raise MemoryProblem(f"there are already {MAX_MEMORIES}. Use /memory to remove some")
        row = {
            "id": new_id(),
            "workspace": _key(workspace),
            "text": text,
            "created_at": utc_now().isoformat(),
        }
        try:
            async with self._engine.begin() as connection:
                await connection.execute(insert(_memories).values(row))
        except SQLAlchemyError as exc:
            raise MemoryProblem(f"cannot save that: {type(exc).__name__}") from None

    async def remove(self, memory_id: str) -> None:
        try:
            async with self._engine.begin() as connection:
                await connection.execute(delete(_memories).where(_memories.c.id == memory_id))
        except SQLAlchemyError as exc:
            raise MemoryProblem(f"cannot forget that: {type(exc).__name__}") from None


def _key(workspace: Path) -> str:
    return str(workspace.resolve())
