from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, QueuedMessage


class QueueFull(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"the queue holds at most {limit} messages")
        self.limit = limit


class MessageQueueService:
    def __init__(self, max_per_chat: int) -> None:
        self._max_per_chat = max_per_chat

    async def add(
        self,
        db: AsyncSession,
        *,
        chat_id: int,
        user_id: int,
        text: str,
        upload_ids: list[int],
        meta: dict[str, Any] | None = None,
    ) -> QueuedMessage:
        # Two adds racing for the last free place would both see it free.
        await db.execute(select(Chat.id).where(Chat.id == chat_id).with_for_update())
        waiting = await db.scalar(
            select(func.count()).select_from(QueuedMessage).where(QueuedMessage.chat_id == chat_id)
        )
        if (waiting or 0) >= self._max_per_chat:
            raise QueueFull(self._max_per_chat)
        row = QueuedMessage(
            chat_id=chat_id, user_id=user_id, text=text, upload_ids=upload_ids, meta=meta or {}
        )
        db.add(row)
        await db.flush()
        await db.refresh(row)
        return row

    async def list(self, db: AsyncSession, chat_id: int) -> Sequence[QueuedMessage]:
        rows = await db.scalars(
            select(QueuedMessage).where(QueuedMessage.chat_id == chat_id).order_by(QueuedMessage.id)
        )
        return rows.all()

    async def remove(self, db: AsyncSession, chat_id: int, queued_id: int) -> bool:
        removed = await db.scalar(
            delete(QueuedMessage)
            .where(QueuedMessage.id == queued_id, QueuedMessage.chat_id == chat_id)
            .returning(QueuedMessage.id)
        )
        return removed is not None

    async def take_next(self, db: AsyncSession, chat_id: int) -> QueuedMessage | None:
        """Removes the oldest message and returns it; it is gone once the caller commits.

        A second drain waits for the first instead of passing it: once the
        first commits it finds nothing, and if the first rolls back it takes
        the same message, so messages go out in the order they came.
        """
        row = await db.scalar(
            select(QueuedMessage)
            .where(QueuedMessage.chat_id == chat_id)
            .order_by(QueuedMessage.id)
            .limit(1)
            .with_for_update()
        )
        if row is None:
            return None
        await db.delete(row)
        await db.flush()
        return row

    async def put_back(self, db: AsyncSession, taken: QueuedMessage) -> None:
        """Returns a taken message to its old place: the queue goes by id."""
        db.add(
            QueuedMessage(
                id=taken.id,
                chat_id=taken.chat_id,
                user_id=taken.user_id,
                text=taken.text,
                upload_ids=list(taken.upload_ids),
                meta=dict(taken.meta),
                created_at=taken.created_at,
            )
        )
        await db.flush()
