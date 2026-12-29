"""/model in Telegram: the Codex model and reasoning effort the user's turns use.

The choice is the user's, the same one the panel's menus set, so it holds
in the panel and in every Telegram chat of theirs. The catalog is the one
of the account their chats run on; a press is checked against it again.
"""

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, User
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.base import SessionLocal
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError
from app.services.codex_prefs.schemas import CodexModel, CodexPreferences
from app.services.codex_prefs.service import (
    CodexPrefsService,
    UnknownModelError,
    UnsupportedReasoningEffortError,
)
from app.tg.markdown import tg_markdown
from app.tg.sessions import ChatSessionStore, topic_key

CALLBACK_PREFIX = "codex:"
_MODEL = "codex:model:"
_EFFORT = "codex:effort:"
_DEFAULT = "-"
_TITLE = (
    "🧠 Модель и рассуждения — для всех твоих чатов, и в панели тоже.\n\nСейчас: {model} · {effort}"
)
_DEFAULT_LABEL = "по умолчанию"
_UNAVAILABLE_TEXT = "Codex сейчас не отдаёт список моделей. Попробуй позже."
_REFUSED_TEXT = "Эта модель или уровень недоступны."
_CHOSEN = "✓ "


class TgCodexView:
    def __init__(self, sessions: ChatSessionStore, prefs: CodexPrefsService) -> None:
        self._sessions = sessions
        self._prefs = prefs

    async def on_command(self, message: Message) -> None:
        if message.from_user is None:
            return
        user_id, sidecar = await self._owner(message, message.from_user)
        rendered = await self._render(user_id, sidecar)
        if rendered is None:
            await message.answer(tg_markdown.escape(_UNAVAILABLE_TEXT))
            return
        await message.answer(rendered[0], reply_markup=rendered[1])

    async def on_callback(self, query: CallbackQuery) -> None:
        if not isinstance(query.message, Message) or query.data is None:
            await query.answer()
            return
        user_id, sidecar = await self._owner(query.message, query.from_user)
        async with SessionLocal() as db:
            current = await self._prefs.get(db, user_id)
            if query.data.startswith(_MODEL):
                chosen = _value(query.data.removeprefix(_MODEL))
                wanted = CodexPreferences(model=chosen, reasoning_effort=None)
            elif query.data.startswith(_EFFORT):
                chosen = _value(query.data.removeprefix(_EFFORT))
                wanted = CodexPreferences(model=current.model, reasoning_effort=chosen)
            else:
                await query.answer()
                return
            try:
                await self._prefs.update(db, user_id, sidecar, wanted)
            except UnknownModelError, UnsupportedReasoningEffortError:
                await query.answer(_REFUSED_TEXT, show_alert=True)
                return
            await db.commit()
        await query.answer()
        rendered = await self._render(user_id, sidecar)
        if rendered is None:
            return
        try:
            await query.message.edit_text(rendered[0], reply_markup=rendered[1])
        except TelegramAPIError:
            # Nothing changed on screen, or the message is too old to edit.
            return

    async def _owner(self, message: Message, user: User) -> tuple[int, SidecarName]:
        _, thread_id = topic_key(message)
        session = await self._sessions.get_or_open(
            tg_user_id=user.id,
            tg_chat_id=message.chat.id,
            tg_message_thread_id=thread_id,
            display_name=user.full_name,
        )
        return session.db_user_id, SidecarName.for_admin(session.is_admin)

    async def _render(
        self, user_id: int, sidecar: SidecarName
    ) -> tuple[str, InlineKeyboardMarkup] | None:
        try:
            models = await self._prefs.list_models(sidecar)
        except AppServerError, OSError, TimeoutError:
            return None
        if not models:
            return None
        async with SessionLocal() as db:
            current = await self._prefs.get(db, user_id)
        model = _effective(models, current.model)
        keyboard = InlineKeyboardBuilder()
        for option in models:
            mark = _CHOSEN if model is not None and option.id == model.id else ""
            keyboard.button(
                text=f"{mark}{option.display_name}", callback_data=f"{_MODEL}{option.id}"
            )
        efforts = [o.value for o in model.supported_reasoning_efforts] if model else []
        effort_mark = _CHOSEN if current.reasoning_effort is None else ""
        keyboard.button(text=f"{effort_mark}{_DEFAULT_LABEL}", callback_data=f"{_EFFORT}{_DEFAULT}")
        for effort in efforts:
            mark = _CHOSEN if effort == current.reasoning_effort else ""
            keyboard.button(text=f"{mark}{effort}", callback_data=f"{_EFFORT}{effort}")
        keyboard.adjust(*([2] * ((len(models) + 1) // 2)), *([3] * ((len(efforts) + 3) // 3)))
        title = _TITLE.format(
            model=model.display_name if model else _DEFAULT_LABEL,
            effort=current.reasoning_effort or _DEFAULT_LABEL,
        )
        return tg_markdown.escape(title), keyboard.as_markup()


def _effective(models: list[CodexModel], model_id: str | None) -> CodexModel | None:
    if model_id is not None:
        return next((m for m in models if m.id == model_id), None)
    return next((m for m in models if m.is_default), None)


def _value(raw: str) -> str | None:
    return None if raw == _DEFAULT else raw
