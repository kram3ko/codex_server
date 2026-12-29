"""A Telegram message turned into a turn, through the same core as the panel.

The message is read into text and uploads, then offered to the chat's
running turn (steered in, or queued); with nothing running, a turn is
started for the worker. The reply is shown by the delivery watcher, which
follows every turn of a Telegram chat however it was started.
"""

import structlog
from aiogram.types import Message
from aiogram.types import User as TgUser

from app.db.base import SessionLocal
from app.models import User
from app.services import rate_limit
from app.services.chats.default import chat_service
from app.services.codex.review import ReviewTarget
from app.services.message_queue.service import QueueFull
from app.services.runtime_settings.default import runtime_settings_service
from app.services.runtime_settings.schemas import MB, user_kind
from app.services.stt.base import STTBackend
from app.services.turns.active import ActiveTurns, Offered
from app.services.turns.attachments import UploadMissing
from app.services.turns.launch import (
    ChatInCall,
    EnqueueFailed,
    PreparedTurn,
    Quote,
    TurnBusy,
    TurnLauncher,
)
from app.services.users.default import user_service
from app.tg.markdown import tg_markdown
from app.tg.media import TgMessage, UploadTooLarge, read_message

_STEERED_TEXT = "↪️ <i>Добавлено в текущий ответ</i>\n\n<blockquote expandable>{text}</blockquote>"
_QUEUED_TEXT = "📥 Codex занят — сообщение в очереди, уйдёт следующим."
_QUEUE_FULL_TEXT = "📥 Очередь полна ({limit}). Дождись ответа или удали лишнее в панели."
_IN_CALL_TEXT = "📞 В этом чате идёт звонок. Напиши, когда он закончится."
_RATE_LIMITED_TEXT = "⏳ Лимит запросов ({scope}={limit}). Попробуй чуть позже."
_TOO_LARGE_TEXT = "📎 Файл слишком большой: лимит {limit} MB."
_FILE_GONE_TEXT = "📎 Файл не найден, пришли его ещё раз."
_NOT_STARTED_TEXT = "⚠ Не удалось запустить Codex: {detail}"
_NOTHING_TO_QUEUE_TEXT = "Напиши текст после /queue."
_BUSY_FOR_REVIEW_TEXT = "Codex ещё отвечает — запусти ревью, когда закончит."

log = structlog.get_logger(__name__)


class TgTurns:
    def __init__(
        self, transcriber: STTBackend, launcher: TurnLauncher, active: ActiveTurns
    ) -> None:
        self._transcriber = transcriber
        self._launcher = launcher
        self._active = active

    async def handle(self, message: Message, *, album_messages: tuple[Message, ...] = ()) -> None:
        """A message sent in the chat: steered in, queued, or the start of a turn."""
        if message.from_user is None:
            return
        opened = await self._open(message, message.from_user, album_messages)
        if opened is not None:
            await self._send(message, *opened, origin_message_id=message.message_id)

    async def say(self, origin: Message, sender: TgUser, text: str) -> None:
        """Text the user picked rather than typed, such as an answer button."""
        found = await self._chat(origin, sender)
        if found is not None:
            user, chat_id = found
            await self._send(origin, user, chat_id, TgMessage(text=text, upload_ids=()))

    async def review(self, origin: Message, sender: TgUser, target: ReviewTarget) -> None:
        """A code review as the chat's next turn; it does not join a running one."""
        found = await self._chat(origin, sender)
        if found is None:
            return
        user, chat_id = found
        if await self._active.running(chat_id) is not None:
            await origin.answer(tg_markdown.escape(_BUSY_FOR_REVIEW_TEXT))
            return
        prepared = await self._launcher.prepare(
            chat_id=chat_id, user=user, text="", upload_ids=[], client_id=None, review=target
        )
        await self._start(origin, user, chat_id, prepared)

    async def _send(
        self,
        message: Message,
        user: User,
        chat_id: int,
        read: TgMessage,
        *,
        origin_message_id: int | None = None,
    ) -> None:
        try:
            prepared = await self._launcher.prepare(
                chat_id=chat_id,
                user=user,
                text=read.text,
                upload_ids=list(read.upload_ids),
                client_id=None,
                quote=_quote_of(read),
                origin_message_id=origin_message_id,
            )
            offered = await self._active.offer(prepared, list(read.upload_ids))
            if offered is Offered.STEERED:
                await message.answer(_STEERED_TEXT.format(text=tg_markdown.escape(read.text)))
                return
            if offered is Offered.QUEUED:
                await message.answer(tg_markdown.escape(_QUEUED_TEXT))
                return
        except QueueFull as exc:
            await message.answer(tg_markdown.escape(_QUEUE_FULL_TEXT.format(limit=exc.limit)))
            return
        except UploadMissing:
            await message.answer(tg_markdown.escape(_FILE_GONE_TEXT))
            return
        if not await self._start(message, user, chat_id, prepared):
            # Another message of the chat started a turn first; this one waits.
            await self._queue(message, user, chat_id, read)

    async def _start(
        self, message: Message, user: User, chat_id: int, prepared: PreparedTurn
    ) -> bool:
        """False when another turn of the chat got there first."""
        try:
            await self._launcher.start(user, prepared)
        except TurnBusy:
            return False
        except ChatInCall:
            await message.answer(tg_markdown.escape(_IN_CALL_TEXT))
        except rate_limit.RateLimited as exc:
            await message.answer(
                tg_markdown.escape(_RATE_LIMITED_TEXT.format(scope=exc.scope, limit=exc.limit))
            )
        except EnqueueFailed as exc:
            log.warning("tg_turn_not_started", chat_id=chat_id, error=str(exc))
            await message.answer(tg_markdown.escape(_NOT_STARTED_TEXT.format(detail=exc)))
        return True

    async def queue(self, message: Message, text: str) -> None:
        """`/queue текст`: the message waits for the running reply, whatever it is."""
        if not text.strip():
            await message.answer(tg_markdown.escape(_NOTHING_TO_QUEUE_TEXT))
            return
        if message.from_user is None:
            return
        opened = await self._open(message, message.from_user, ())
        if opened is None:
            return
        user, chat_id, read = opened
        await self._queue(message, user, chat_id, read.model_copy(update={"text": text.strip()}))

    async def _queue(self, message: Message, user: User, chat_id: int, read: TgMessage) -> None:
        try:
            await self._active.enqueue(chat_id, user.id, read.text, list(read.upload_ids))
        except QueueFull as exc:
            await message.answer(tg_markdown.escape(_QUEUE_FULL_TEXT.format(limit=exc.limit)))
            return
        await message.answer(tg_markdown.escape(_QUEUED_TEXT))

    async def _open(
        self, message: Message, sender: TgUser, album_messages: tuple[Message, ...]
    ) -> tuple[User, int, TgMessage] | None:
        found = await self._chat(message, sender)
        if found is None:
            return None
        user, chat_id = found
        limits = await runtime_settings_service.get()
        try:
            read = await read_message(
                message,
                self._transcriber,
                db_user_id=user.id,
                db_chat_id=chat_id,
                max_upload_bytes=limits.max_upload_bytes(user_kind(user)),
                album_messages=album_messages,
            )
        except UploadTooLarge as exc:
            await message.answer(tg_markdown.escape(_TOO_LARGE_TEXT.format(limit=exc.limit // MB)))
            return None
        if read.empty:
            return None
        return user, chat_id, read

    @staticmethod
    async def _chat(message: Message, sender: TgUser) -> tuple[User, int] | None:
        if message.chat is None:
            return None
        display_name = sender.full_name or sender.username
        thread_id = message.message_thread_id if message.is_topic_message else None
        async with SessionLocal() as db:
            user = await user_service.get_or_create_by_tg(db, sender.id, display_name)
            chat = await chat_service.get_or_create_for_tg(db, user.id, message.chat.id, thread_id)
            chat_id = chat.id
            await db.commit()
        return user, chat_id


def _quote_of(read: TgMessage) -> Quote | None:
    if read.quoted_text is None or read.reply_to_message_id is None:
        return None
    return Quote(text=read.quoted_text, source_message_id=read.reply_to_message_id)
