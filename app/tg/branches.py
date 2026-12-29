"""/fork and /revert in Telegram, through the panel's branching.

/fork copies the chat into a new forum topic, Codex's thread included;
where topics cannot be made, the branch opens as a panel chat instead.
/revert takes the chat back to before the user's message it answers (their
last one by default), in our history and in Codex's, after a confirmation;
the message is sent back so it can be changed and sent again.
"""

import contextlib

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message
from aiogram.types import User as TgUser
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SessionLocal
from app.models import Chat, MessageRole, User
from app.models import Message as StoredMessage
from app.services.chat_branching.service import (
    BranchBusy,
    BranchChatMissing,
    BranchError,
    BranchOpener,
    BranchPointInvalid,
    ChatBranching,
)
from app.services.chats.service import ChatService
from app.services.turns.launch import ORIGIN_MESSAGE_META_KEY
from app.tg.markdown import tg_markdown
from app.tg.media import quoted_message
from app.tg.panel import panel_url
from app.tg.sessions import ChatSessionStore, topic_key

CALLBACK_PREFIX = "branch:"
_REVERT = "branch:revert:"
_CANCEL = "branch:cancel"
_TOPIC_NAME = "🌿 {title}"
_TOPIC_NAME_MAX = 128
_UNTITLED = "Ветка"
_PREVIEW_CHARS = 120
_FORKED_HERE_TEXT = (
    "🌿 Ветка чата «{title}»: история и контекст Codex скопированы, продолжай здесь."
)
_FORKED_TOPIC_TEXT = "🌿 Ветка открыта в новой теме «{name}»."
_FORKED_PANEL_TEXT = "🌿 Темы тут не создать — ветка открыта в панели: «{title}»."
_REVERT_ASK_TEXT = (
    "↩️ Откатить чат до этого сообщения? Оно и всё после удалится — и у Codex тоже.\n\n«{text}»"
)
_REVERTED_TEXT = "↩️ Откатил. Вот твоё сообщение — поправь и отправь снова:"
_CANCELLED_TEXT = "Оставил как есть."
_NOT_YOURS_TEXT = "Откатить можно до своего сообщения: ответь на него командой /revert."
_ERROR_TEXT = {
    BranchBusy: "Codex ещё отвечает или идёт звонок — попробуй после.",
    BranchChatMissing: "Чат не найден.",
    BranchPointInvalid: "В чате ещё нечего ветвить или откатывать.",
}


class TgBranches:
    def __init__(
        self, sessions: ChatSessionStore, branching: ChatBranching, chats: ChatService
    ) -> None:
        self._sessions = sessions
        self._branching = branching
        self._chats = chats

    async def on_fork(self, message: Message) -> None:
        if message.from_user is None or message.bot is None:
            return
        user, chat = await self._owner(message, message.from_user)
        title = chat.title or _UNTITLED
        name = _TOPIC_NAME.format(title=title)[:_TOPIC_NAME_MAX]
        thread_id = await _new_topic(message.bot, message.chat.id, name)
        opener = None if thread_id is None else self._topic_opener(message.chat.id, thread_id)
        try:
            branch = await self._branching.fork(user, chat.id, None, open_branch=opener)
        except BranchError as exc:
            if thread_id is not None:
                with contextlib.suppress(TelegramAPIError):
                    await message.bot.delete_forum_topic(message.chat.id, thread_id)
            await message.answer(tg_markdown.escape(_error_text(exc)))
            return
        if thread_id is not None:
            await message.bot.send_message(
                chat_id=message.chat.id,
                message_thread_id=thread_id,
                text=tg_markdown.escape(_FORKED_HERE_TEXT.format(title=title)),
            )
            await message.answer(tg_markdown.escape(_FORKED_TOPIC_TEXT.format(name=name)))
            return
        text = _FORKED_PANEL_TEXT.format(title=branch.title or _UNTITLED)
        url = panel_url()
        await message.answer(tg_markdown.escape(f"{text}\n{url}" if url else text))

    async def on_revert(self, message: Message) -> None:
        if message.from_user is None:
            return
        _, chat = await self._owner(message, message.from_user)
        reply = quoted_message(message)
        point = await _user_message(chat.id, reply.message_id if reply is not None else None)
        if point is None:
            await message.answer(tg_markdown.escape(_NOT_YOURS_TEXT))
            return
        keyboard = InlineKeyboardBuilder()
        keyboard.button(text="↩️ Откатить", callback_data=f"{_REVERT}{point.id}")
        keyboard.button(text="Отмена", callback_data=_CANCEL)
        text = _REVERT_ASK_TEXT.format(text=_preview(point.text))
        await message.answer(tg_markdown.escape(text), reply_markup=keyboard.as_markup())

    async def on_callback(self, query: CallbackQuery) -> None:
        if not isinstance(query.message, Message) or query.data is None:
            await query.answer()
            return
        if query.data == _CANCEL:
            await query.answer()
            await _replace(query.message, _CANCELLED_TEXT)
            return
        if not query.data.startswith(_REVERT):
            await query.answer()
            return
        user, chat = await self._owner(query.message, query.from_user)
        try:
            reverted = await self._branching.revert(
                user, chat.id, int(query.data.removeprefix(_REVERT))
            )
        except BranchError as exc:
            await query.answer(_error_text(exc), show_alert=True)
            return
        await query.answer()
        await _replace(query.message, _REVERTED_TEXT)
        if reverted.text.strip():
            await query.message.answer(tg_markdown.escape(reverted.text))

    def _topic_opener(self, tg_chat_id: int, thread_id: int) -> BranchOpener:
        async def open_topic_chat(db: AsyncSession, user_id: int) -> Chat:
            return await self._chats.get_or_create_for_tg(db, user_id, tg_chat_id, thread_id)

        return open_topic_chat

    async def _owner(self, message: Message, sender: TgUser) -> tuple[User, Chat]:
        """The stored user and the chat of this Telegram chat or topic."""
        _, thread_id = topic_key(message)
        session = await self._sessions.get_or_open(
            tg_user_id=sender.id,
            tg_chat_id=message.chat.id,
            tg_message_thread_id=thread_id,
            display_name=sender.full_name,
        )
        async with SessionLocal() as db:
            user = await db.get(User, session.db_user_id)
            chat = await db.get(Chat, session.db_chat_id)
        if user is None or chat is None:
            raise LookupError("the session's user or chat is gone")
        return user, chat


async def _new_topic(bot: Bot, tg_chat_id: int, name: str) -> int | None:
    try:
        topic = await bot.create_forum_topic(chat_id=tg_chat_id, name=name)
    except TelegramAPIError:
        # Not a forum, or the bot may not manage topics: the panel takes the branch.
        return None
    return topic.message_thread_id


async def _user_message(chat_id: int, origin_message_id: int | None) -> StoredMessage | None:
    """The user's message that was sent as `origin_message_id`, or their last one."""
    query = select(StoredMessage).where(
        StoredMessage.chat_id == chat_id, StoredMessage.role == MessageRole.USER
    )
    if origin_message_id is not None:
        query = query.where(
            StoredMessage.meta[ORIGIN_MESSAGE_META_KEY].as_integer() == origin_message_id
        )
    async with SessionLocal() as db:
        return await db.scalar(query.order_by(StoredMessage.id.desc()).limit(1))


async def _replace(message: Message, text: str) -> None:
    with contextlib.suppress(TelegramAPIError):
        await message.edit_text(tg_markdown.escape(text))


def _preview(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _PREVIEW_CHARS else f"{flat[: _PREVIEW_CHARS - 1]}…"


def _error_text(exc: BranchError) -> str:
    return _ERROR_TEXT.get(type(exc), str(exc))
