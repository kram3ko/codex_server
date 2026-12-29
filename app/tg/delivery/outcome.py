"""A turn's outcome put into its Telegram chat, so that a retry repeats nothing.

The outcome is a fixed sequence of messages: the rest of the reply after
what the streamed message shows, the voice note, the files, the review's
fix button; or a notice of the error. Each one sent is counted in the
delivery ledger, and a retry skips what is counted. Flood waits and
network trouble are waited out; a chat that refuses for good is given up.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import StrEnum
from io import BytesIO

import structlog
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from sqlalchemy import func, select

from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.models import TURN_TERMINAL_STATUSES, Message, MessageRole, Turn, TurnStatus, Upload
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage import poller as usage_poller
from app.services.tts.default import spoken_replies
from app.services.turns.default import turn_service
from app.services.turns.schemas import TurnRow
from app.services.uploads.default import upload_service
from app.tg.delivery.ledger import DeliveryLedger, DeliveryState
from app.tg.delivery.output import send_html, send_plain, send_upload, send_voice, text_pieces
from app.tg.delivery.progress import TurnProgressReporter
from app.tg.delivery.target import TgTarget
from app.tg.review import offer_fix

_SEND_ATTEMPTS = 4
_VOICE_WAIT_SECONDS = 180.0
_REPLY_UPLOAD_KEYS = ("upload_ids", "file_upload_ids")

_LIMIT_TEXT = "⏳ Лимит Codex исчерпан. Снова доступен в {at}."
_LIMIT_TIME_FORMAT = "%H:%M %d.%m"
_STOPPED_TEXT = "⏹ Остановлено."
_STOPPED_CODES = frozenset({"cancelled", "user_cancelled", "codex_reported_interrupted"})
_DROPPED_TEXT = "⚠ Codex оборвал ответ. Контекст сохранён — можно писать дальше."
_EMPTY_TEXT = "Codex ничего не ответил. Попробуй переформулировать."
_ERROR_TEXT = "Codex error [{code}]: {detail}"

log = structlog.get_logger(__name__)


def limit_text(until: datetime) -> str:
    """When Codex may answer again, in the server's local time."""
    return _LIMIT_TEXT.format(at=until.astimezone().strftime(_LIMIT_TIME_FORMAT))


class Shown(StrEnum):
    # The outcome is in the chat, or Telegram refused it for good.
    SETTLED = "settled"
    # No outcome to send yet: the server is going down, or the turn still runs.
    CUT_SHORT = "cut_short"
    # Telegram could not be reached; worth another try.
    UNSENT = "unsent"


class Parts:
    """The outcome's messages in order; those already counted are skipped."""

    def __init__(self, ledger: DeliveryLedger, turn_id: int, state: DeliveryState) -> None:
        self._ledger = ledger
        self._turn_id = turn_id
        self._sent = state.parts_sent
        self._next = 0
        self.shown_chars = state.shown_chars

    async def send(self, part: Callable[[], Awaitable[object]]) -> None:
        self._next += 1
        if self._next <= self._sent:
            return
        await part()
        self._sent = self._next
        await self._ledger.sent_parts(self._turn_id, self._sent)

    async def note_shown(self, chars: int) -> None:
        self.shown_chars = chars
        await self._ledger.shown(self._turn_id, chars)


async def send_outcome(
    ledger: DeliveryLedger, turn_id: int, send: Callable[[Parts], Awaitable[bool]]
) -> Shown:
    """Sends the outcome; `send` returns False when there is none to send yet."""
    for attempt in range(_SEND_ATTEMPTS):
        try:
            parts = Parts(ledger, turn_id, await ledger.state(turn_id))
            if not await send(parts):
                return Shown.CUT_SHORT
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
        except (TelegramNetworkError, TelegramServerError) as exc:
            log.warning("tg_delivery_retry", turn_id=turn_id, error=str(exc))
            await asyncio.sleep(2**attempt)
        except TelegramAPIError as exc:
            # Blocked, the chat gone, or a message Telegram will never take.
            log.warning("tg_delivery_refused", turn_id=turn_id, error=str(exc))
            return Shown.SETTLED
        else:
            return Shown.SETTLED
    return Shown.UNSENT


class TurnOutcome:
    """What a finished turn leaves in the chat, sent part by part."""

    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def reply(
        self,
        parts: Parts,
        target: TgTarget,
        progress: TurnProgressReporter,
        done: chat_pb2.DoneEvent,
        streamed: str,
        *,
        voice: bool,
        review: bool,
    ) -> bool:
        text = done.final_text or streamed
        stored = done.message if done.HasField("message") else None
        uploads = await self._uploads_of(stored.id if stored else None)
        if not text.strip() and not uploads:
            await parts.send(lambda: send_plain(self._bot, target, _EMPTY_TEXT))
            return True
        # A voice question is answered by voice; the text is the fallback.
        voice_note = await self._voice_note(stored.id) if voice and stored else None
        if voice_note is not None:
            await parts.send(lambda: send_voice(self._bot, target, voice_note))
        else:
            if parts.shown_chars is None:
                shown = "" if voice else await progress.finalize_stream(text)
                # A reply the model rewrote after streaming it is sent whole.
                await parts.note_shown(len(shown) if text.startswith(shown) else 0)
            for piece in text_pieces(text[parts.shown_chars or 0 :].lstrip()):
                await parts.send(lambda piece=piece: send_html(self._bot, target, piece))
        for upload in uploads:
            await parts.send(lambda upload=upload: send_upload(self._bot, target, upload))
        if review:
            await parts.send(lambda: offer_fix(self._bot, target))
        return True

    async def failed(
        self, parts: Parts, target: TgTarget, turn: TurnRow, code: str, detail: str
    ) -> bool:
        text = await _failure_text(turn, code, detail)
        await parts.send(lambda: send_plain(self._bot, target, text))
        return True

    async def closed(self, parts: Parts, target: TgTarget, turn: TurnRow) -> bool:
        """The stream ended with no outcome of its own: the turn row tells it."""
        async with SessionLocal() as db:
            closed = await turn_service.get_by_id(db, turn.id)
        if closed is None or closed.status not in TURN_TERMINAL_STATUSES:
            return False
        if closed.status is TurnStatus.COMPLETED:
            await self._stored_reply(parts, target, closed)
        elif closed.status is TurnStatus.CANCELLED:
            await parts.send(lambda: send_plain(self._bot, target, _STOPPED_TEXT))
        else:
            code = closed.error_code or CodexErrorCode.STREAM_DROPPED
            await self.failed(parts, target, closed, code, "")
        return True

    async def _stored_reply(self, parts: Parts, target: TgTarget, turn: TurnRow) -> None:
        """The reply as saved, for a turn whose stream no longer holds it.

        A reply split by steering is several messages: all of the turn's,
        up to the next turn's question.
        """
        async with SessionLocal() as db:
            next_question = await db.scalar(
                select(func.min(Turn.user_message_id)).where(
                    Turn.chat_id == turn.chat_id, Turn.user_message_id > turn.user_message_id
                )
            )
            query = select(Message).where(
                Message.chat_id == turn.chat_id,
                Message.role == MessageRole.ASSISTANT,
                Message.id > turn.user_message_id,
            )
            if next_question is not None:
                query = query.where(Message.id < next_question)
            replies = list(await db.scalars(query.order_by(Message.id)))
        if not replies:
            await parts.send(lambda: send_plain(self._bot, target, _EMPTY_TEXT))
            return
        for reply in replies:
            for piece in text_pieces(reply.text) if reply.text.strip() else []:
                await parts.send(lambda piece=piece: send_html(self._bot, target, piece))
            for upload in await self._uploads_of(reply.id):
                await parts.send(lambda upload=upload: send_upload(self._bot, target, upload))

    @staticmethod
    async def _voice_note(message_id: int) -> bytes | None:
        upload_id = await spoken_replies.wait(message_id, _VOICE_WAIT_SECONDS)
        if upload_id is None:
            return None
        async with SessionLocal() as db:
            upload = await db.get(Upload, upload_id)
        if upload is None:
            return None
        buf = BytesIO()
        await upload_service.download_to_stream(upload, buf)
        return buf.getvalue()

    @staticmethod
    async def _uploads_of(message_id: int | None) -> list[Upload]:
        if message_id is None:
            return []
        async with SessionLocal() as db:
            message = await db.get(Message, message_id)
            meta = (message.meta if message is not None else None) or {}
            ids = [upload_id for key in _REPLY_UPLOAD_KEYS for upload_id in meta.get(key, [])]
            uploads = [await db.get(Upload, upload_id) for upload_id in ids]
        return [upload for upload in uploads if upload is not None]


async def _failure_text(turn: TurnRow, code: str, detail: str) -> str:
    if code == CodexErrorCode.USAGE_LIMIT:
        return limit_text(await usage_poller.limit_hit(SidecarName.normalize(turn.sidecar)))
    if code in (CodexErrorCode.STREAM_DROPPED, CodexErrorCode.TURN_TIMEOUT):
        return _DROPPED_TEXT
    if code in _STOPPED_CODES:
        return _STOPPED_TEXT
    return _ERROR_TEXT.format(code=code, detail=detail or "unknown error")
