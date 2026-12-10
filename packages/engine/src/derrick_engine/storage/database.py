"""The SQLite database."""

import os
from pathlib import Path
from typing import Any, Self

from sqlalchemy import URL, MetaData, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

metadata = MetaData()

SCHEMA_VERSION = 1
"""Raise this when the tables change, and add a migration."""


class StorageError(Exception):
    """The database cannot be used. The message is safe to show."""


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME", "")
    # The XDG specification says to ignore relative paths.
    root = Path(base) if Path(base).is_absolute() else Path.home() / ".local/share"
    return root / "derrick"


class Database:
    """Shared by every Derrick process. Use `open`, then close it or use `async with`."""

    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    @classmethod
    async def open(cls, path: Path | None = None) -> Self:
        """Open or create a database, by default in the data directory.

        Only the user can read it, because it records what they do.
        """
        path = path or data_dir() / "derrick.db"
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.close(os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600))
        except OSError as exc:
            raise StorageError(f"cannot open {path}: {exc.strerror}") from None

        engine = create_async_engine(URL.create("sqlite+aiosqlite", database=str(path)))
        event.listen(engine.sync_engine, "connect", _configure)
        try:
            async with engine.begin() as connection:
                version = await connection.scalar(text("PRAGMA user_version"))
                if version not in (0, SCHEMA_VERSION):
                    raise StorageError(f"{path} is from a different version of Derrick")
                await connection.run_sync(metadata.create_all)
                await connection.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        except SQLAlchemyError as exc:
            await engine.dispose()
            raise StorageError(f"cannot open {path}: {type(exc).__name__}") from None
        except BaseException:
            await engine.dispose()
            raise
        return cls(engine)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self.engine.dispose()


def _configure(connection: Any, _: object) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA busy_timeout = 5000")  # wait for other processes
    cursor.execute("PRAGMA journal_mode = WAL")  # read while another process writes
    cursor.close()
