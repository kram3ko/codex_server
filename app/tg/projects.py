"""/project in Telegram: pick the folder this chat's Codex works in.

The choice is kept on the chat and shown in a pinned message, so the chat
says at a glance which project it is in.
"""

import structlog
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.base import SessionLocal
from app.services.chats.service import ChatService
from app.services.codex.transport import AppServerError
from app.services.projects.service import Projects, UnknownProject
from app.services.sessions.store import ChatSession
from app.tg.markdown import tg_markdown
from app.tg.sessions import ChatSessionStore, topic_key

PICK_PREFIX = "project:"
PAGE_PREFIX = "project_page:"
HOME_LABEL = "Codex Server"
PAGE_SIZE = 10
_COLUMNS = 2
# Telegram drops buttons whose data is longer; such folders are left out.
_CALLBACK_DATA_MAX_BYTES = 64

log = structlog.get_logger(__name__)


class TGProjectPicker:
    def __init__(self, sessions: ChatSessionStore, projects: Projects, chats: ChatService) -> None:
        self._sessions = sessions
        self._projects = projects
        self._chats = chats

    async def on_command(self, message: Message) -> None:
        if message.from_user is None:
            return
        _, thread_id = topic_key(message)
        session = await self._sessions.get_or_open(
            tg_user_id=message.from_user.id,
            tg_chat_id=message.chat.id,
            tg_message_thread_id=thread_id,
            display_name=message.from_user.full_name,
        )
        if not session.is_admin:
            await message.answer(tg_markdown.escape("Проекты доступны только админу."))
            return
        try:
            keyboard = await self._keyboard(0)
        except AppServerError as exc:
            log.warning("tg_projects_list_failed", error=str(exc))
            await message.answer(tg_markdown.escape("Codex сейчас не отвечает, попробуй позже."))
            return
        current = await self._current(session)
        await message.answer(
            tg_markdown.escape(
                f"📁 Сейчас: {current or HOME_LABEL}\nВыбери проект для этого чата:"
            ),
            reply_markup=keyboard,
        )

    async def on_callback(self, query: CallbackQuery) -> None:
        message = query.message
        if not isinstance(message, Message) or query.data is None:
            await query.answer()
            return
        session = await self._sessions.get(topic_key(message))
        if session is None or not session.is_admin:
            await query.answer("Нет доступа")
            return
        try:
            if query.data.startswith(PAGE_PREFIX):
                page = int(query.data.removeprefix(PAGE_PREFIX))
                await message.edit_reply_markup(reply_markup=await self._keyboard(page))
                await query.answer()
                return
            project = query.data.removeprefix(PICK_PREFIX) or None
            if project is not None:
                await self._projects.check(project)
        except UnknownProject:
            await query.answer("Такой папки уже нет")
            return
        except AppServerError as exc:
            log.warning("tg_projects_list_failed", error=str(exc))
            await query.answer("Codex сейчас не отвечает")
            return
        async with SessionLocal() as db:
            await self._chats.set_project(db, session.db_chat_id, project)
            await db.commit()
        await message.edit_text(tg_markdown.escape(f"📁 Проект: {project or HOME_LABEL}"))
        try:
            await message.pin(disable_notification=True)
        except TelegramAPIError as exc:
            log.warning("tg_project_pin_failed", error=str(exc))
        await query.answer("Готово")

    async def _current(self, session: ChatSession) -> str | None:
        async with SessionLocal() as db:
            chat = await self._chats.get(db, session.db_chat_id)
        return chat.project if chat else None

    async def _keyboard(self, page: int) -> InlineKeyboardMarkup:
        names = [
            name
            for name in await self._projects.list()
            if len((PICK_PREFIX + name).encode()) <= _CALLBACK_DATA_MAX_BYTES
        ]
        pages = max(1, -(-len(names) // PAGE_SIZE))
        page = min(max(page, 0), pages - 1)
        builder = InlineKeyboardBuilder()
        for name in names[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
            builder.button(text=name, callback_data=PICK_PREFIX + name)
        builder.adjust(_COLUMNS)
        nav = InlineKeyboardBuilder()
        if page > 0:
            nav.button(text="‹", callback_data=f"{PAGE_PREFIX}{page - 1}")
        nav.button(text=f"🏠 {HOME_LABEL}", callback_data=PICK_PREFIX)
        if page < pages - 1:
            nav.button(text="›", callback_data=f"{PAGE_PREFIX}{page + 1}")
        builder.attach(nav)
        return builder.as_markup()
