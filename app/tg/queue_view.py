"""/queue in Telegram: what waits behind the running reply, and changing it.

`/queue текст` lines a message up; `/queue` alone shows the chat's queue with
a button to drop each message and one to send the next one now. The server
checks the chat again on every press, so a button from another topic or an
old list cannot touch a queue it does not belong to.
"""

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.db.base import SessionLocal
from app.models import QueuedMessage
from app.services.message_queue.drain import QueueDrain, SendOutcome
from app.services.message_queue.service import MessageQueueService
from app.tg.actors import TgActor, TgActors
from app.tg.markdown import tg_markdown
from app.tg.turns import TgTurns

CALLBACK_PREFIX = "queue:"
_DROP = "queue:drop:"
_NEXT = "queue:next"
_PREVIEW_CHARS = 60
_EMPTY_TEXT = "📭 Очередь пуста. `/queue текст` поставит сообщение в очередь."
_LIST_TITLE = "📥 В очереди ({count}):"
_SENT_TEXT = "▶ Отправляю следующее."
_NOT_YOURS_TEXT = "Удалить можно своё сообщение; чужие — владелец чата или админ."
_NOT_SENT_TEXT = {
    SendOutcome.EMPTY: "Очередь пуста.",
    SendOutcome.HELD: "Лимит Codex исчерпан — уйдёт, когда сбросится.",
    SendOutcome.REFUSED: "Сейчас не выйдет: Codex ещё отвечает.",
}


class TgQueueView:
    def __init__(
        self,
        actors: TgActors,
        turns: TgTurns,
        queue: MessageQueueService,
        drain: QueueDrain,
    ) -> None:
        self._actors = actors
        self._turns = turns
        self._queue = queue
        self._drain = drain

    async def on_command(self, message: Message, args: str | None) -> None:
        if args and args.strip():
            await self._turns.queue(message, args)
            return
        if message.from_user is None:
            return
        actor = await self._actors.of(message, message.from_user)
        text, markup = await self._render(actor.chat.id)
        await message.answer(text, reply_markup=markup)

    async def on_callback(self, query: CallbackQuery) -> None:
        if not isinstance(query.message, Message) or query.data is None:
            await query.answer()
            return
        actor = await self._actors.of(query.message, query.from_user)
        chat_id = actor.chat.id
        if query.data == _NEXT:
            outcome = await self._drain.send_next(chat_id)
            notice = _SENT_TEXT if outcome is SendOutcome.STARTED else _NOT_SENT_TEXT[outcome]
            await query.answer(notice)
        elif query.data.startswith(_DROP):
            if not await self._drop(actor, int(query.data.removeprefix(_DROP))):
                await query.answer(_NOT_YOURS_TEXT, show_alert=True)
                return
            await query.answer()
        else:
            await query.answer()
            return
        text, markup = await self._render(chat_id)
        try:
            await query.message.edit_text(text, reply_markup=markup)
        except TelegramAPIError:
            # The list did not change, or the message is too old to edit.
            return

    async def _drop(self, actor: TgActor, queued_id: int) -> bool:
        """Drops the message if it is the sender's own, or the sender manages the chat."""
        async with SessionLocal() as db:
            waiting = {item.id: item for item in await self._queue.list(db, actor.chat.id)}
            item = waiting.get(queued_id)
            if item is not None and item.user_id != actor.user.id and not actor.may_manage_chat:
                return False
            await self._queue.remove(db, actor.chat.id, queued_id)
            await db.commit()
        return True

    async def _render(self, chat_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
        async with SessionLocal() as db:
            waiting = list(await self._queue.list(db, chat_id))
        if not waiting:
            return tg_markdown.escape(_EMPTY_TEXT), None
        lines = [_LIST_TITLE.format(count=len(waiting))]
        lines += [f"{place}. {_preview(item)}" for place, item in enumerate(waiting, start=1)]
        keyboard = InlineKeyboardBuilder()
        for place, item in enumerate(waiting, start=1):
            keyboard.button(text=f"🗑 {place}", callback_data=f"{_DROP}{item.id}")
        keyboard.button(text="▶ Отправить следующее", callback_data=_NEXT)
        keyboard.adjust(*([4] * ((len(waiting) + 3) // 4)), 1)
        return tg_markdown.escape("\n".join(lines)), keyboard.as_markup()


def _preview(item: QueuedMessage) -> str:
    text = " ".join(item.text.split()) or "📎 файл"
    return text if len(text) <= _PREVIEW_CHARS else f"{text[: _PREVIEW_CHARS - 1]}…"
