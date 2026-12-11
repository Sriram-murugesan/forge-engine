"""Remembers which workspaces' instructions the user has approved."""

from hashlib import sha256
from pathlib import Path

from sqlalchemy import Column, String, Table, delete, insert, select
from sqlalchemy.exc import SQLAlchemyError

from derrick_engine.storage import Database, StorageError, metadata

_approvals = Table(
    "approved_instructions",
    metadata,
    Column("workspace", String, primary_key=True),
    Column("sha256", String, nullable=False),
)


class InstructionApprovals:
    """Approval covers the exact text, so a change to the file needs approval again."""

    def __init__(self, database: Database, approved: dict[str, str]) -> None:
        self._engine = database.engine
        self._approved = approved

    @classmethod
    async def load(cls, database: Database) -> "InstructionApprovals":
        try:
            async with database.engine.connect() as connection:
                rows = (await connection.execute(select(_approvals))).all()
        except SQLAlchemyError as exc:
            raise StorageError(f"cannot read approvals: {type(exc).__name__}") from None
        return cls(database, {row.workspace: row.sha256 for row in rows})

    def is_approved(self, workspace: Path, text: str) -> bool:
        return self._approved.get(_key(workspace)) == _hash(text)

    async def approve(self, workspace: Path, text: str) -> None:
        key, value = _key(workspace), _hash(text)
        try:
            async with self._engine.begin() as connection:
                await connection.execute(delete(_approvals).where(_approvals.c.workspace == key))
                await connection.execute(insert(_approvals).values(workspace=key, sha256=value))
        except SQLAlchemyError as exc:
            raise StorageError(f"cannot save the approval: {type(exc).__name__}") from None
        self._approved[key] = value


def _key(workspace: Path) -> str:
    return str(workspace.resolve())


def _hash(text: str) -> str:
    return sha256(text.encode()).hexdigest()
