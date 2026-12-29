"""Append/list messages inside a Chat. Tx boundary lives at the caller."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Message, MessageRole
from app.services.chats.default import chat_service


class MessageService:
    async def append(
        self,
        session: AsyncSession,
        chat_id: int,
        role: MessageRole,
        text: str,
        meta: dict[str, Any] | None = None,
    ) -> Message:
        message = Message(chat_id=chat_id, role=role, text=text, meta=meta)
        session.add(message)
        await chat_service.touch_last_msg_at(session, chat_id)
        await session.flush()
        return message

    async def delete_many(
        self,
        session: AsyncSession,
        message_ids: Sequence[int],
    ) -> None:
        """Bulk delete by id. Caller тримає tx — flush у одній транзакції з
        sibling INSERT/UPDATE (наприклад final-persist + DELETE partials)."""
        if not message_ids:
            return
        await session.execute(delete(Message).where(Message.id.in_(message_ids)))

    async def delete_turn_partials(self, session: AsyncSession, chat_id: int, turn_id: int) -> None:
        await session.execute(
            delete(Message).where(
                Message.chat_id == chat_id,
                Message.meta["turn_id"].as_integer() == turn_id,
                Message.meta["partial"].as_boolean().is_(True),
            )
        )

    async def update_text(
        self,
        session: AsyncSession,
        message_id: int,
        text: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        msg = await session.get(Message, message_id)
        if msg is None:
            return
        msg.text = text
        msg.meta = meta  # always assign — allow clearing stale partial flag
        await session.flush()

    async def list(
        self,
        session: AsyncSession,
        chat_id: int,
        limit: int = 50,
        before_id: int | None = None,
    ) -> list[Message]:
        # Cursor-based infinite scroll: DESC query + reverse so caller always
        # gets ascending order. `before_id` стабільний до конкурентних insert'ів,
        # offset зрушиться, cursor — ні.
        stmt = select(Message).where(Message.chat_id == chat_id)
        if before_id is not None:
            stmt = stmt.where(Message.id < before_id)
        rows = await session.execute(
            stmt.order_by(Message.id.desc()).limit(limit),
        )
        return list(reversed(rows.scalars().all()))

    async def list_recent(
        self,
        session: AsyncSession,
        chat_id: int,
        limit: int = 50,
        after_id: int | None = None,
    ) -> list[Message]:
        query = select(Message).where(Message.chat_id == chat_id)
        if after_id is not None:
            query = query.where(Message.id > after_id)
        rows = await session.execute(query.order_by(Message.id.desc()).limit(limit))
        return list(reversed(rows.scalars().all()))
