"""One turn of a Telegram chat, read from its stream and shown in the chat.

The worker runs the turn; this only reads what it publishes, the same frames
the panel reads. A turn is shown by one server process at a time, and is
marked once its reply is out, so a process that starts after a restart picks
up what was left and never sends a reply twice. A failure to post to
Telegram is a delivery problem, logged as such; it does not touch the turn.
"""

import asyncio
import contextlib
from datetime import datetime
from io import BytesIO
from uuid import uuid4

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.http_runtime import draining
from app.models import TURN_TERMINAL_STATUSES, Chat, ChatSource, Message, TurnStatus, Upload
from app.services.cache.default import cache
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.events import NoticeKind
from app.services.codex.review import REVIEW_META_KEY
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage import poller as usage_poller
from app.services.tts.default import spoken_replies
from app.services.turns.default import turn_service, turn_stream
from app.services.turns.schemas import TurnRow
from app.services.uploads.default import upload_service
from app.tg.delivery.output import send_plain, send_text, send_upload, send_voice
from app.tg.delivery.progress import TurnProgressReporter
from app.tg.delivery.target import TgTarget
from app.tg.questions import show_questions
from app.tg.review import offer_fix

_CLAIM_KEY = "tg:delivery:{turn_id}"
_DELIVERED_KEY = "tg:delivered:{turn_id}"
_BEGUN_KEY = "tg:begun:{turn_id}"
_CLAIM_SECONDS = 60
_CLAIM_REFRESH_SECONDS = 20.0
_VOICE_WAIT_SECONDS = 180.0
_REPLY_UPLOAD_KEYS = ("upload_ids", "file_upload_ids")
_AUDIO_KEY = "audio_upload_ids"

_LIMIT_TEXT = "⏳ Лимит Codex исчерпан. Снова доступен в {at}."
_LIMIT_TIME_FORMAT = "%H:%M %d.%m"
_NOTICE_TEXTS: dict[str, str] = {
    NoticeKind.REROUTED: "🔀 Codex сменил модель: {text}",
    NoticeKind.WARNING: "⚠️ {text}",
}
_STOPPED_TEXT = "⏹ Остановлено."
_STOPPED_CODES = frozenset({"cancelled", "user_cancelled", "codex_reported_interrupted"})
_DROPPED_TEXT = "⚠ Codex оборвал ответ. Контекст сохранён — можно писать дальше."
_EMPTY_TEXT = "Codex ничего не ответил. Попробуй переформулировать."
_ERROR_TEXT = "Codex error [{code}]: {detail}"

log = structlog.get_logger(__name__)


def limit_text(until: datetime) -> str:
    """When Codex may answer again, in the server's local time."""
    return _LIMIT_TEXT.format(at=until.astimezone().strftime(_LIMIT_TIME_FORMAT))


class TurnFollower:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot
        self._holder = uuid4().hex

    async def follow(self, turn_id: int) -> None:
        """Shows the turn if it belongs to Telegram and nobody shows it yet."""
        try:
            async with SessionLocal() as db:
                turn = await turn_service.get_by_id(db, turn_id)
                chat = await db.get(Chat, turn.chat_id) if turn is not None else None
                asked = await db.get(Message, turn.user_message_id) if turn is not None else None
            if turn is None or chat is None or chat.source is not ChatSource.TELEGRAM:
                return
            target = TgTarget.of(chat)
            if target is None or not await self._claim(turn_id):
                return
        except SQLAlchemyError, RedisError, OSError:
            log.exception("tg_delivery_start_failed", turn_id=turn_id)
            return
        asked_meta = (asked.meta if asked is not None else None) or {}
        voice = bool(asked_meta.get(_AUDIO_KEY))
        review = REVIEW_META_KEY in asked_meta
        keeper = asyncio.create_task(self._keep_claim(turn_id), name=f"tg-claim:{turn_id}")
        try:
            delivered = await self._show(turn, target, voice=voice, review=review)
            if delivered:
                await cache.current().set(
                    _DELIVERED_KEY.format(turn_id=turn_id), "1", ex=settings.TURN_STREAM_TTL_S
                )
        except RedisError, SQLAlchemyError, OSError:
            log.exception("tg_delivery_failed", turn_id=turn_id)
        finally:
            keeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await keeper
            with contextlib.suppress(RedisError, OSError):
                await cache.current().delete(_CLAIM_KEY.format(turn_id=turn_id))

    async def delivered(self, turn_id: int) -> bool:
        return bool(await cache.current().exists(_DELIVERED_KEY.format(turn_id=turn_id)))

    async def cut_short(self, turn_id: int) -> bool:
        """Begun but not finished: the process showing it went away."""
        redis = cache.current()
        return bool(await redis.exists(_BEGUN_KEY.format(turn_id=turn_id))) and not bool(
            await redis.exists(_DELIVERED_KEY.format(turn_id=turn_id))
        )

    async def _claim(self, turn_id: int) -> bool:
        if await self.delivered(turn_id):
            return False
        claimed = await cache.current().set(
            _CLAIM_KEY.format(turn_id=turn_id), self._holder, nx=True, ex=_CLAIM_SECONDS
        )
        if claimed:
            await cache.current().set(
                _BEGUN_KEY.format(turn_id=turn_id), "1", ex=settings.TURN_STREAM_TTL_S
            )
        return bool(claimed)

    async def _keep_claim(self, turn_id: int) -> None:
        while True:
            await asyncio.sleep(_CLAIM_REFRESH_SECONDS)
            with contextlib.suppress(RedisError, OSError):
                await cache.current().expire(_CLAIM_KEY.format(turn_id=turn_id), _CLAIM_SECONDS)

    async def _show(self, turn: TurnRow, target: TgTarget, *, voice: bool, review: bool) -> bool:
        """True once the turn's outcome is in the chat; False if cut short by a restart."""
        progress = TurnProgressReporter(self._bot, target, draft_id=turn.id)
        await progress.start()
        buffer = ""
        try:
            async for event in turn_stream.tail(turn.id, ""):
                kind = event.WhichOneof("kind")
                if kind == "token":
                    buffer += event.token.delta
                    if not voice:
                        await progress.note_partial(buffer)
                elif kind == "tool_call":
                    await progress.note_tool(event.tool_call.name)
                elif kind == "tool_result":
                    result = event.tool_result
                    await progress.mark_tool_done(result.name, error=result.HasField("error"))
                elif kind == "notice":
                    await self._notice(target, event.notice)
                elif kind == "question":
                    await show_questions(self._bot, target, turn.id, event.question)
                elif kind == "done":
                    await self._done(target, progress, event.done, buffer, voice=voice)
                    if review:
                        await offer_fix(self._bot, target)
                    return True
                elif kind == "error":
                    await self._failed(target, turn, event.error.code, event.error.detail)
                    return True
            if draining.is_set():
                return False
            return await self._closed_without_frame(turn, target)
        except TelegramAPIError as exc:
            log.warning("tg_delivery_rejected", turn_id=turn.id, error=str(exc))
            return True
        finally:
            await progress.stop()

    async def _done(
        self,
        target: TgTarget,
        progress: TurnProgressReporter,
        done: chat_pb2.DoneEvent,
        streamed: str,
        *,
        voice: bool,
    ) -> None:
        text = done.final_text or streamed
        stored = done.message if done.HasField("message") else None
        uploads = await self._reply_uploads(stored.id if stored else None)
        if not text.strip() and not uploads:
            await send_plain(self._bot, target, _EMPTY_TEXT)
            return
        # A voice question is answered by voice; the text is the fallback.
        spoken = voice and stored is not None and await self._spoken(target, stored.id)
        if not spoken:
            shown = "" if voice else await progress.finalize_stream(text)
            rest = _after(text, shown)
            if rest:
                await send_text(self._bot, target, rest)
        for upload in uploads:
            await send_upload(self._bot, target, upload)

    async def _spoken(self, target: TgTarget, message_id: int) -> bool:
        upload_id = await spoken_replies.wait(message_id, _VOICE_WAIT_SECONDS)
        if upload_id is None:
            return False
        async with SessionLocal() as db:
            upload = await db.get(Upload, upload_id)
        if upload is None:
            return False
        await send_voice(self._bot, target, await _bytes_of(upload))
        return True

    async def _reply_uploads(self, message_id: int | None) -> list[Upload]:
        if message_id is None:
            return []
        async with SessionLocal() as db:
            message = await db.get(Message, message_id)
            meta = (message.meta if message is not None else None) or {}
            ids = [upload_id for key in _REPLY_UPLOAD_KEYS for upload_id in meta.get(key, [])]
            uploads = [await db.get(Upload, upload_id) for upload_id in ids]
        return [upload for upload in uploads if upload is not None]

    async def _notice(self, target: TgTarget, notice: chat_pb2.NoticeEvent) -> None:
        template = _NOTICE_TEXTS.get(notice.kind)
        if template is not None:
            await send_plain(self._bot, target, template.format(text=notice.text))

    async def _failed(self, target: TgTarget, turn: TurnRow, code: str, detail: str) -> None:
        if code == CodexErrorCode.USAGE_LIMIT:
            until = await usage_poller.limit_hit(SidecarName.normalize(turn.sidecar))
            await send_plain(self._bot, target, limit_text(until))
            return
        if code in (CodexErrorCode.STREAM_DROPPED, CodexErrorCode.TURN_TIMEOUT):
            await send_plain(self._bot, target, _DROPPED_TEXT)
            return
        if code in _STOPPED_CODES:
            await send_plain(self._bot, target, _STOPPED_TEXT)
            return
        await send_plain(
            self._bot, target, _ERROR_TEXT.format(code=code, detail=detail or "unknown error")
        )

    async def _closed_without_frame(self, turn: TurnRow, target: TgTarget) -> bool:
        """The stream ended with no outcome of its own: the turn row tells it."""
        async with SessionLocal() as db:
            closed = await turn_service.get_by_id(db, turn.id)
        if closed is None or closed.status not in TURN_TERMINAL_STATUSES:
            return False
        if closed.status is TurnStatus.CANCELLED:
            await send_plain(self._bot, target, _STOPPED_TEXT)
        elif closed.status is TurnStatus.FAILED:
            await self._failed(
                target, closed, closed.error_code or CodexErrorCode.STREAM_DROPPED, ""
            )
        return True


def _after(text: str, shown: str) -> str:
    """What is left once the streamed part is on screen; all of it if the
    model rewrote what it had streamed."""
    if not shown or not text.startswith(shown):
        return text
    return text[len(shown) :].lstrip()


async def _bytes_of(upload: Upload) -> bytes:
    buf = BytesIO()
    await upload_service.download_to_stream(upload, buf)
    return buf.getvalue()
