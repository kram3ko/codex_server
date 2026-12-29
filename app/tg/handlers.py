"""Thin aiogram handlers — delegate to the turn core and the session store."""

from datetime import UTC, datetime

import structlog
from aiogram.types import CallbackQuery, Message, User

from app.db.base import SessionLocal
from app.models import EventKind
from app.services.chats.default import chat_service
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage import poller as usage_poller
from app.services.codex_usage.default import usage_limits
from app.services.codex_usage.service import CodexUsage, UsageWindow
from app.services.events.default import event_service
from app.services.sessions.store import ChatSession
from app.services.turns.active import ActiveTurns
from app.tg.albums import AlbumCollector
from app.tg.delivery.follower import limit_text
from app.tg.delivery.progress import CB_TURN_STOP
from app.tg.markdown import tg_markdown
from app.tg.sessions import ChatSessionStore, topic_key
from app.tg.turns import TgTurns

_NO_USAGE_TEXT = "📊 Codex ещё не сообщил свои лимиты."

log = structlog.get_logger(__name__)


class TGHandlers:
    def __init__(
        self,
        sessions: ChatSessionStore,
        turns: TgTurns,
        active: ActiveTurns,
        albums: AlbumCollector,
    ) -> None:
        self._sessions = sessions
        self._turns = turns
        self._active = active
        self._albums = albums

    async def on_start(self, message: Message) -> None:
        await message.answer(
            tg_markdown.escape(
                "Bot is running. Send text, photo, or voice — Codex will reply here.",
            )
        )

    async def on_reset(self, message: Message) -> None:
        if message.chat is None:
            return
        existed = await self._sessions.reset(topic_key(message))
        await message.answer(
            tg_markdown.escape(
                "Session reset." if existed else "No active session.",
            )
        )

    async def on_new(self, message: Message) -> None:
        # Очищає DB-кеш thread_id; наступний turn відкриє свіжий thread.
        if message.chat is None:
            return
        session = await self._sessions.get(topic_key(message))
        if session is None:
            await message.answer(tg_markdown.escape("New thread will open with the next message."))
            return
        async with SessionLocal() as db:
            await chat_service.set_codex_thread_id(db, session.db_chat_id, None)
            await event_service.emit(
                db,
                EventKind.THREAD_RESET,
                chat_id=session.db_chat_id,
                user_id=session.db_user_id,
            )
            await db.commit()
        await message.answer(tg_markdown.escape("New thread will open with the next message."))

    async def on_stop(self, message: Message) -> None:
        if message.chat is None or message.from_user is None:
            return
        stopped = await self._stop(message, message.from_user)
        await message.answer(
            tg_markdown.escape("Останавливаю." if stopped else "Сейчас ничего не выполняется."),
        )

    async def on_limits(self, message: Message) -> None:
        """Codex usage of the account this user's chats run on, read fresh."""
        if message.from_user is None:
            return
        session = await self._session_of(message, message.from_user)
        sidecar = SidecarName.for_admin(session.is_admin)
        await usage_poller.publish_for(sidecar)
        usage = await usage_poller.stored(sidecar)
        until = await usage_limits.until(sidecar)
        lines = [_format_codex_usage(usage) if usage is not None else _NO_USAGE_TEXT]
        if until is not None:
            lines.append(limit_text(until))
        await message.answer(tg_markdown.escape("\n\n".join(lines)))

    async def on_callback(self, query: CallbackQuery) -> None:
        # `query.message` may be an InaccessibleMessage (deleted): it has no
        # topic to find the chat by, so there is nothing to stop.
        if query.data != CB_TURN_STOP or not isinstance(query.message, Message):
            await query.answer()
            return
        stopped = await self._stop(query.message, query.from_user)
        await query.answer("Останавливаю" if stopped else "Сейчас ничего не выполняется")

    async def _stop(self, message: Message, user: User) -> bool:
        session = await self._session_of(message, user)
        return await self._active.interrupt(session.db_chat_id)

    async def _session_of(self, message: Message, user: User) -> ChatSession:
        _, thread_id = topic_key(message)
        return await self._sessions.get_or_open(
            tg_user_id=user.id,
            tg_chat_id=message.chat.id,
            tg_message_thread_id=thread_id,
            display_name=user.full_name,
        )

    async def on_incoming(self, message: Message) -> None:
        if message.chat is None:
            return
        album = await self._albums.collect(message)
        if album is not None:
            await self._turns.handle(album[0], album_messages=album)


def _format_codex_usage(usage: CodexUsage) -> str:
    plan = usage.plan_type or "unknown"
    sections: list[list[str]] = []
    if usage.primary is not None:
        sections.append(_format_window("5h", usage.primary))
    if usage.secondary is not None:
        sections.append(_format_window("week", usage.secondary))
    blocks = [[f"📊 Codex usage · {plan}"], *sections]
    if usage.updated_at is not None:
        blocks.append([f"updated {_format_dt(usage.updated_at)}"])
    return "\n\n".join("\n".join(b) for b in blocks)


def _format_window(label: str, window: UsageWindow) -> list[str]:
    used = round(window.used_percent)
    left = round(window.left_percent)
    return [
        f"{label}   {_usage_dots(window.used_percent)} {used}% used",
        f"left {left}%",
        f"reset {_format_dt(window.resets_at)}",
    ]


def _usage_dots(used_percent: float, *, width: int = 10) -> str:
    filled = max(0, min(width, round(width * used_percent / 100)))
    icon = _usage_icon(used_percent)
    return icon * filled + "⚪" * (width - filled)


def _usage_icon(used_percent: float) -> str:
    if used_percent >= 80:
        return "🔴"
    if used_percent >= 50:
        return "🟡"
    return "🟢"


def _format_dt(value: datetime | None) -> str:
    if value is None:
        return "unknown"
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
