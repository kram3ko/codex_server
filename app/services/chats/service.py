"""Chat CRUD + Codex thread persistence."""

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.models import Chat, ChatSource, Message

# Characters of a message shown around the first match.
SNIPPET_CONTEXT_CHARS = 60
_LIKE_ESCAPE = "\\"


@dataclass(frozen=True)
class SearchHit:
    chat: Chat
    message_id: int
    snippet: str


def snippet_around(text: str, query: str) -> str:
    at = text.lower().find(query.lower())
    if at < 0:
        return text[: SNIPPET_CONTEXT_CHARS * 2]
    start = max(at - SNIPPET_CONTEXT_CHARS, 0)
    end = at + len(query) + SNIPPET_CONTEXT_CHARS
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _like_pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class ChatService:
    async def get(self, session: AsyncSession, chat_id: int) -> Chat | None:
        return await session.get(Chat, chat_id)

    async def get_or_create_for_tg(
        self,
        session: AsyncSession,
        user_id: int,
        tg_chat_id: int,
        tg_message_thread_id: int | None = None,
    ) -> Chat:
        # Forum-topic = окремий чат. Личка/General → thread_id IS NULL.
        # `is_(None)` бо `== None` у SQLAlchemy дає `= NULL` (завжди UNKNOWN).
        thread_cond = (
            Chat.tg_message_thread_id.is_(None)
            if tg_message_thread_id is None
            else Chat.tg_message_thread_id == tg_message_thread_id
        )
        existing = (
            await session.execute(
                select(Chat).where(
                    Chat.source == ChatSource.TELEGRAM,
                    Chat.tg_chat_id == tg_chat_id,
                    thread_cond,
                ),
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        chat = Chat(
            user_id=user_id,
            source=ChatSource.TELEGRAM,
            tg_chat_id=tg_chat_id,
            tg_message_thread_id=tg_message_thread_id,
        )
        session.add(chat)
        await session.flush()
        return chat

    async def create_web_chat(self, session: AsyncSession, user_id: int) -> Chat:
        chat = Chat(user_id=user_id, source=ChatSource.WEB)
        session.add(chat)
        await session.flush()
        return chat

    async def count_web_for_user(self, session: AsyncSession, user_id: int) -> int:
        result = await session.execute(
            select(func.count(Chat.id)).where(
                Chat.user_id == user_id,
                Chat.source == ChatSource.WEB,
            ),
        )
        return int(result.scalar_one())

    async def get_or_create_for_web(self, session: AsyncSession, user_id: int) -> Chat:
        existing = (
            (
                await session.execute(
                    select(Chat)
                    .where(
                        Chat.source == ChatSource.WEB,
                        Chat.user_id == user_id,
                        Chat.archived_at.is_(None),
                    )
                    .order_by(Chat.id.asc())
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            return existing
        return await self.create_web_chat(session, user_id)

    async def set_codex_thread_id(
        self,
        session: AsyncSession,
        chat_id: int,
        thread_id: str | None,
    ) -> None:
        await session.execute(
            update(Chat).where(Chat.id == chat_id).values(codex_thread_id=thread_id),
        )

    async def start_fresh_context(self, session: AsyncSession, chat_id: int) -> None:
        """The next turn opens a new thread that knows nothing said so far."""
        last = await session.scalar(select(func.max(Message.id)).where(Message.chat_id == chat_id))
        await session.execute(
            update(Chat)
            .where(Chat.id == chat_id)
            .values(codex_thread_id=None, history_after_message_id=last)
        )

    async def set_projects(
        self,
        session: AsyncSession,
        chat_id: int,
        project: str | None,
        related: list[str],
        *,
        tell_thread: bool,
    ) -> None:
        await session.execute(
            update(Chat)
            .where(Chat.id == chat_id)
            .values(project=project, related_projects=related, projects_changed=tell_thread)
        )

    async def mark_projects_told(self, session: AsyncSession, chat_id: int) -> None:
        await session.execute(update(Chat).where(Chat.id == chat_id).values(projects_changed=False))

    async def touch_last_msg_at(self, session: AsyncSession, chat_id: int) -> None:
        await session.execute(
            update(Chat).where(Chat.id == chat_id).values(last_msg_at=func.now()),
        )

    async def list_for_user(
        self,
        session: AsyncSession,
        user_id: int,
        limit: int = 50,
        source: ChatSource | None = None,
        archived: bool = False,
    ) -> list[Chat]:
        """Pinned chats first, then the most recently active."""
        stmt = select(Chat).where(Chat.user_id == user_id)
        if source is not None:
            stmt = stmt.where(Chat.source == source)
        stmt = stmt.where(Chat.archived_at.is_not(None) if archived else Chat.archived_at.is_(None))
        stmt = stmt.order_by(Chat.pinned_at.desc().nulls_last(), Chat.last_msg_at.desc()).limit(
            limit
        )
        rows = await session.execute(stmt)
        return list(rows.scalars())

    async def search(
        self,
        session: AsyncSession,
        user_id: int,
        query: str,
        *,
        source: ChatSource | None,
        limit: int,
    ) -> list[SearchHit]:
        """Chats whose title or messages contain `query`, newest message first,
        one hit per chat."""
        pattern = _like_pattern(query)
        owned = [Chat.user_id == user_id]
        if source is not None:
            owned.append(Chat.source == source)
        newest = (
            select(Message.chat_id, func.max(Message.id).label("message_id"))
            .join(Chat, Chat.id == Message.chat_id)
            .where(*owned, Message.text.ilike(pattern, escape=_LIKE_ESCAPE))
            .group_by(Message.chat_id)
            .subquery()
        )
        rows = await session.execute(
            select(Chat, Message)
            .join(newest, newest.c.chat_id == Chat.id)
            .join(Message, Message.id == newest.c.message_id)
            .order_by(Message.id.desc())
            .limit(limit)
        )
        hits = [
            SearchHit(chat=chat, message_id=message.id, snippet=snippet_around(message.text, query))
            for chat, message in rows
        ]
        found = {hit.chat.id for hit in hits}
        if len(hits) < limit:
            titled = await session.scalars(
                select(Chat)
                .where(
                    *owned,
                    Chat.title.ilike(pattern, escape=_LIKE_ESCAPE),
                    Chat.id.not_in(found) if found else Chat.id.is_not(None),
                )
                .order_by(Chat.last_msg_at.desc())
                .limit(limit - len(hits))
            )
            hits += [SearchHit(chat=chat, message_id=0, snippet="") for chat in titled]
        return hits
