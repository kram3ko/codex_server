"""What has been delivered to Telegram, kept in Postgres so a lost Redis forgets nothing.

One row per Telegram turn the bot began to show: whether its outcome is in
the chat, how many of the outcome's messages already went out, and how
much of the reply the streamed message shows. A showing that is retried
reads it and sends only what is missing.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, ChatSource, TgDelivery, Turn


@dataclass(frozen=True)
class DeliveryState:
    parts_sent: int
    shown_chars: int | None


class DeliveryLedger:
    def __init__(self, sessions: Callable[[], AsyncSession]) -> None:
        self._sessions = sessions

    async def is_delivered(self, turn_id: int) -> bool:
        async with self._sessions() as db:
            delivered_at = await db.scalar(
                select(TgDelivery.delivered_at).where(TgDelivery.turn_id == turn_id)
            )
        return delivered_at is not None

    async def state(self, turn_id: int) -> DeliveryState:
        """Opens the turn's row on first use."""
        async with self._sessions() as db:
            await db.execute(insert(TgDelivery).values(turn_id=turn_id).on_conflict_do_nothing())
            row = (
                await db.execute(select(TgDelivery).where(TgDelivery.turn_id == turn_id))
            ).scalar_one()
            await db.commit()
        return DeliveryState(parts_sent=row.parts_sent, shown_chars=row.shown_chars)

    async def sent_parts(self, turn_id: int, parts_sent: int) -> None:
        await self._set(turn_id, parts_sent=parts_sent)

    async def shown(self, turn_id: int, chars: int) -> None:
        await self._set(turn_id, shown_chars=chars)

    async def delivered(self, turn_id: int) -> None:
        await self._set(turn_id, delivered_at=datetime.now(UTC))

    async def failed_attempt(self, turn_id: int) -> int:
        """Counts a showing Telegram could not take; returns how many there were."""
        async with self._sessions() as db:
            attempts = await db.scalar(
                update(TgDelivery)
                .where(TgDelivery.turn_id == turn_id)
                .values(attempts=TgDelivery.attempts + 1)
                .returning(TgDelivery.attempts)
            )
            await db.commit()
        return attempts or 0

    async def undelivered(self, since: datetime) -> list[int]:
        """Telegram turns started since `since` whose outcome is not in the chat yet."""
        async with self._sessions() as db:
            rows = await db.scalars(
                select(Turn.id)
                .join(Chat, Chat.id == Turn.chat_id)
                .outerjoin(TgDelivery, TgDelivery.turn_id == Turn.id)
                .where(
                    Chat.source == ChatSource.TELEGRAM,
                    Turn.created_at >= since,
                    TgDelivery.delivered_at.is_(None),
                )
                .order_by(Turn.id)
            )
            return list(rows)

    async def _set(self, turn_id: int, **values: object) -> None:
        async with self._sessions() as db:
            await db.execute(update(TgDelivery).where(TgDelivery.turn_id == turn_id).values(values))
            await db.commit()
