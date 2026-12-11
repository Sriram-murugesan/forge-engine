"""A conversation that is being held."""

import asyncio
from pathlib import Path

from derrick_engine.context import Conversation
from derrick_engine.sessions.store import SessionStore


class Session:
    """Use `open`."""

    def __init__(
        self,
        session_id: str,
        conversation: Conversation,
        *,
        store: SessionStore | None,
        saved: int,
        workspace: Path | None,
    ) -> None:
        self.conversation = conversation
        self._id = session_id
        self._store = store
        self._saved = saved
        self._workspace = workspace
        self._lock = asyncio.Lock()
        self._saving: asyncio.Task[None] | None = None

    @classmethod
    async def open(
        cls, session_id: str, store: SessionStore | None, workspace: Path | None
    ) -> "Session":
        """Continue a saved session, or start a new one. Without a store, nothing is saved."""
        messages = await store.load(session_id) if store else ()
        return cls(
            session_id,
            Conversation(messages),
            store=store,
            saved=len(messages),
            workspace=workspace,
        )

    async def save(self) -> None:
        """Save what's new. Once started, this finishes even if the caller is cancelled."""
        if self._store is not None:
            self._saving = asyncio.create_task(self._save(self._store))
            await asyncio.shield(self._saving)

    async def finish_saving(self) -> None:
        if self._saving is not None:
            await asyncio.gather(self._saving, return_exceptions=True)

    async def _save(self, store: SessionStore) -> None:
        async with self._lock:
            messages = self.conversation.messages
            if new := messages[self._saved :]:
                await store.append(self._id, new, position=self._saved, workspace=self._workspace)
                self._saved = len(messages)
