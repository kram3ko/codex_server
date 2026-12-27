from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import QueuedMessage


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
    ) -> QueuedMessage:
        waiting = await db.scalar(
            select(func.count()).select_from(QueuedMessage).where(QueuedMessage.chat_id == chat_id)
        )
        if (waiting or 0) >= self._max_per_chat:
            raise QueueFull(self._max_per_chat)
        row = QueuedMessage(chat_id=chat_id, user_id=user_id, text=text, upload_ids=upload_ids)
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

        A message another transaction is taking is skipped, so two drains
        never start the same one.
        """
        row = await db.scalar(
            select(QueuedMessage)
            .where(QueuedMessage.chat_id == chat_id)
            .order_by(QueuedMessage.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        await db.delete(row)
        await db.flush()
        return row
