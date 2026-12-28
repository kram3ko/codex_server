"""/project in Telegram: the folder this chat's Codex works in, and the other
projects it is told about.

The choice is kept on the chat. The picker message stays as the chat's
pinned note, so it shows the projects at a glance and changes them in place.
"""

import structlog
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.base import SessionLocal
from app.models import Chat
from app.services.chats.service import ChatService
from app.services.codex.transport import AppServerError
from app.services.projects.assign import ChatProjects, ProjectsBusy
from app.services.projects.service import Projects, UnknownProject
from app.tg.markdown import tg_markdown
from app.tg.sessions import ChatSessionStore, topic_key

CALLBACK_PREFIX = "project"
_MAIN = "project:"
_ALSO = "project_also:"
_PAGE = "project_page:"
HOME_LABEL = "Codex Server"
PAGE_SIZE = 8
# Telegram drops buttons whose data is longer; such folders are left out.
_CALLBACK_DATA_MAX_BYTES = 64
# The page number rides in the data, so this much is kept for it.
_PAGE_DIGITS = 3
_HINT = "Нажми проект — Codex работает в нём. ＋ — Codex знает и про этот проект."

log = structlog.get_logger(__name__)


class TGProjectPicker:
    def __init__(
        self,
        sessions: ChatSessionStore,
        projects: Projects,
        assign: ChatProjects,
        chats: ChatService,
    ) -> None:
        self._sessions = sessions
        self._projects = projects
        self._assign = assign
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
        chat = await self._chat(session.db_chat_id)
        try:
            keyboard = await self._keyboard(chat, 0)
        except AppServerError as exc:
            log.warning("tg_projects_list_failed", error=str(exc))
            await message.answer(tg_markdown.escape("Codex сейчас не отвечает, попробуй позже."))
            return
        await message.answer(_text(chat), reply_markup=keyboard)

    async def on_callback(self, query: CallbackQuery) -> None:
        message = query.message
        data = query.data
        if not isinstance(message, Message) or data is None:
            await query.answer()
            return
        session = await self._sessions.get(topic_key(message))
        if session is None or not session.is_admin:
            await query.answer("Нет доступа")
            return
        chat = await self._chat(session.db_chat_id)
        try:
            if data.startswith(_PAGE):
                await message.edit_reply_markup(
                    reply_markup=await self._keyboard(chat, int(data.removeprefix(_PAGE)))
                )
                await query.answer()
                return
            if data.startswith(_ALSO):
                page, name = _split(data.removeprefix(_ALSO))
                related = list(chat.related_projects)
                related = [n for n in related if n != name] if name in related else [*related, name]
                project = chat.project
            else:
                page, name = _split(data.removeprefix(_MAIN))
                project, related = name or None, list(chat.related_projects)
            await self._assign.assign(chat.id, session.db_user_id, project, related)
        except UnknownProject:
            await query.answer("Такой папки уже нет")
            return
        except ProjectsBusy:
            await query.answer("Дождись конца ответа")
            return
        except AppServerError as exc:
            log.warning("tg_projects_list_failed", error=str(exc))
            await query.answer("Codex сейчас не отвечает")
            return
        chat = await self._chat(chat.id)
        await message.edit_text(_text(chat), reply_markup=await self._keyboard(chat, page))
        try:
            await message.pin(disable_notification=True)
        except TelegramAPIError as exc:
            log.warning("tg_project_pin_failed", error=str(exc))
        await query.answer("Готово")

    async def _chat(self, chat_id: int) -> Chat:
        async with SessionLocal() as db:
            chat = await self._chats.get(db, chat_id)
        if chat is None:
            raise LookupError(f"chat {chat_id} is gone")
        return chat

    async def _keyboard(self, chat: Chat, page: int) -> InlineKeyboardMarkup:
        limit = _CALLBACK_DATA_MAX_BYTES - len(_ALSO) - _PAGE_DIGITS - 1
        names = [name for name in await self._projects.list() if len(name.encode()) <= limit]
        pages = max(1, -(-len(names) // PAGE_SIZE))
        page = min(max(page, 0), pages - 1)
        builder = InlineKeyboardBuilder()
        widths: list[int] = []
        for name in names[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
            is_main = name == chat.project
            builder.button(
                text=f"● {name}" if is_main else name, callback_data=f"{_MAIN}{page}:{name}"
            )
            if is_main:
                widths.append(1)
                continue
            also = name in chat.related_projects
            builder.button(text="✓ тоже" if also else "＋", callback_data=f"{_ALSO}{page}:{name}")
            widths.append(2)
        home = "● " + HOME_LABEL if chat.project is None else HOME_LABEL
        builder.button(text=f"🏠 {home}", callback_data=f"{_MAIN}{page}:")
        widths.append(1)
        nav = 0
        if page > 0:
            builder.button(text="‹", callback_data=f"{_PAGE}{page - 1}")
            nav += 1
        if page < pages - 1:
            builder.button(text="›", callback_data=f"{_PAGE}{page + 1}")
            nav += 1
        if nav:
            widths.append(nav)
        builder.adjust(*widths)
        return builder.as_markup()


def _split(rest: str) -> tuple[int, str]:
    page, _, name = rest.partition(":")
    return int(page), name


def _text(chat: Chat) -> str:
    place = chat.project or HOME_LABEL
    if chat.related_projects:
        place += " + " + ", ".join(chat.related_projects)
    return tg_markdown.escape(f"📁 {place}\n{_HINT}")
