"""One turn of a Telegram chat, read from its stream and shown in the chat.

The worker runs the turn; this only reads what it publishes, the same frames
the panel reads. One server process at a time shows a turn, under a claim
it keeps renewing; the others wait until the turn is delivered or the claim
lapses, so a process that died is taken over. A turn is marked delivered
only once its outcome is in the chat, or Telegram refused it for good.

A failure to post to Telegram is a delivery problem, logged as such; it
never touches the turn. Progress that fails to show is skipped; the outcome
is sent again after a flood wait or a network error, and the whole turn is
shown again a few times before it is given up.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import StrEnum
from io import BytesIO
from uuid import uuid4

import structlog
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.http_runtime import draining
from app.models import (
    TURN_TERMINAL_STATUSES,
    Chat,
    ChatSource,
    Message,
    MessageRole,
    Turn,
    TurnStatus,
    Upload,
)
from app.services.cache.default import cache
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.events import NoticeKind
from app.services.codex.review import REVIEW_META_KEY
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage import poller as usage_poller
from app.services.signals import Signal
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
_ATTEMPTS_KEY = "tg:attempts:{turn_id}"
_RELEASED_CHANNEL = "tg:delivery:released"
_CLAIM_SECONDS = 60
_CLAIM_REFRESH_SECONDS = 20.0
_SEND_ATTEMPTS = 4
_SHOW_ATTEMPTS = 3
_SHOW_RETRY_PAUSE_SECONDS = 30.0
# The claim is renewed and released only by the process holding it, so one
# whose claim lapsed and was taken over cannot cut the new holder short.
_RENEW_IF_HELD = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('expire', KEYS[1], ARGV[2]) end return 0"
)
_RELEASE_IF_HELD = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
)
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


class Shown(StrEnum):
    # The outcome is in the chat, or Telegram refused it for good.
    SETTLED = "settled"
    # The server is going down; another start picks the turn up.
    CUT_SHORT = "cut_short"
    # Telegram could not be reached; worth another try.
    UNSENT = "unsent"


class TurnFollower:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot
        self._holder = uuid4().hex
        self._released = Signal(cache.current, _RELEASED_CHANNEL)

    async def follow(self, turn_id: int) -> None:
        """Shows the turn if it belongs to Telegram and is not delivered yet."""
        try:
            async with SessionLocal() as db:
                turn = await turn_service.get_by_id(db, turn_id)
                chat = await db.get(Chat, turn.chat_id) if turn is not None else None
                asked = await db.get(Message, turn.user_message_id) if turn is not None else None
        except SQLAlchemyError, OSError:
            log.exception("tg_delivery_start_failed", turn_id=turn_id)
            return
        if turn is None or chat is None or chat.source is not ChatSource.TELEGRAM:
            return
        target = TgTarget.of(chat)
        if target is None:
            return
        asked_meta = (asked.meta if asked is not None else None) or {}
        voice = bool(asked_meta.get(_AUDIO_KEY))
        review = REVIEW_META_KEY in asked_meta
        try:
            while await self._take(turn_id):
                shown = await self._show_claimed(turn, target, voice=voice, review=review)
                if shown is not Shown.UNSENT or not await self._may_retry(turn_id):
                    return
                await asyncio.sleep(_SHOW_RETRY_PAUSE_SECONDS)
        except RedisError, SQLAlchemyError, OSError:
            log.exception("tg_delivery_failed", turn_id=turn_id)

    async def delivered(self, turn_id: int) -> bool:
        return bool(await cache.current().exists(_DELIVERED_KEY.format(turn_id=turn_id)))

    async def _take(self, turn_id: int) -> bool:
        """Claims the turn; while another process holds it, waits for it to
        deliver or let go, and takes over once its claim lapses."""
        async with self._released.listen() as released:
            while not draining.is_set():
                if await self.delivered(turn_id):
                    return False
                if await cache.current().set(
                    _CLAIM_KEY.format(turn_id=turn_id), self._holder, nx=True, ex=_CLAIM_SECONDS
                ):
                    return True
                await released.next(_CLAIM_SECONDS)
        return False

    async def _show_claimed(
        self, turn: TurnRow, target: TgTarget, *, voice: bool, review: bool
    ) -> Shown:
        """Shows the turn while the claim holds; a lost claim stops the showing."""
        showing = asyncio.create_task(self._show(turn, target, voice=voice, review=review))
        keeper = asyncio.create_task(self._keep_claim(turn.id), name=f"tg-claim:{turn.id}")
        try:
            await asyncio.wait({showing, keeper}, return_when=asyncio.FIRST_COMPLETED)
            if not showing.done():
                log.warning("tg_delivery_claim_lost", turn_id=turn.id)
                showing.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await showing
                return Shown.CUT_SHORT
            shown = showing.result()
            if shown is Shown.SETTLED:
                await self._mark_delivered(turn.id)
            return shown
        finally:
            for task in (showing, keeper):
                task.cancel()
            await asyncio.gather(showing, keeper, return_exceptions=True)
            with contextlib.suppress(RedisError, OSError):
                await cache.current().eval(
                    _RELEASE_IF_HELD, 1, _CLAIM_KEY.format(turn_id=turn.id), self._holder
                )
                await self._released.send(str(turn.id))

    async def _mark_delivered(self, turn_id: int) -> None:
        await cache.current().set(
            _DELIVERED_KEY.format(turn_id=turn_id), "1", ex=settings.TURN_STREAM_TTL_S
        )

    async def _may_retry(self, turn_id: int) -> bool:
        """Counts a failed showing; past the limit this process stops trying.

        The turn stays undelivered, so the next start tries it once more.
        """
        key = _ATTEMPTS_KEY.format(turn_id=turn_id)
        attempts = await cache.current().incr(key)
        await cache.current().expire(key, settings.TURN_STREAM_TTL_S)
        if attempts < _SHOW_ATTEMPTS:
            return True
        log.error("tg_delivery_postponed", turn_id=turn_id, attempts=attempts)
        return False

    async def _keep_claim(self, turn_id: int) -> None:
        """Renews the claim; returns once another process holds it."""
        while True:
            await asyncio.sleep(_CLAIM_REFRESH_SECONDS)
            try:
                renewed = await cache.current().eval(
                    _RENEW_IF_HELD,
                    1,
                    _CLAIM_KEY.format(turn_id=turn_id),
                    self._holder,
                    str(_CLAIM_SECONDS),
                )
            except (RedisError, OSError) as exc:
                # Redis out of reach is not a lost claim; the next renewal tries again.
                log.warning("tg_delivery_claim_renew_failed", turn_id=turn_id, error=str(exc))
                continue
            if not renewed:
                return

    async def _show(self, turn: TurnRow, target: TgTarget, *, voice: bool, review: bool) -> Shown:
        progress = TurnProgressReporter(self._bot, target, draft_id=turn.id)
        await progress.start()
        buffer = ""
        outcome: chat_pb2.ChatEvent | None = None
        try:
            async for event in turn_stream.tail(turn.id, ""):
                kind = event.WhichOneof("kind")
                if kind in ("done", "error"):
                    outcome = event
                    break
                if kind == "token":
                    buffer += event.token.delta
                try:
                    await self._progress(event, kind, turn, target, progress, buffer, voice=voice)
                except TelegramAPIError as exc:
                    log.warning("tg_progress_failed", turn_id=turn.id, kind=kind, error=str(exc))
            if outcome is not None and outcome.HasField("done"):
                done = outcome.done

                async def reply() -> None:
                    await self._done(target, progress, done, buffer, voice=voice)
                    if review:
                        await offer_fix(self._bot, target)

                return await send_outcome(turn.id, reply)
            if outcome is not None:
                error = outcome.error
                return await send_outcome(
                    turn.id, lambda: self._failed(target, turn, error.code, error.detail)
                )
            if draining.is_set():
                return Shown.CUT_SHORT
            return await send_outcome(turn.id, lambda: self._closed_without_frame(turn, target))
        finally:
            await progress.stop()

    async def _progress(
        self,
        event: chat_pb2.ChatEvent,
        kind: str | None,
        turn: TurnRow,
        target: TgTarget,
        progress: TurnProgressReporter,
        buffer: str,
        *,
        voice: bool,
    ) -> None:
        if kind == "token" and not voice:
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

    async def _stored_reply(self, target: TgTarget, turn: TurnRow) -> None:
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
            await send_plain(self._bot, target, _EMPTY_TEXT)
            return
        for reply in replies:
            if reply.text.strip():
                await send_text(self._bot, target, reply.text)
            for upload in await self._reply_uploads(reply.id):
                await send_upload(self._bot, target, upload)

    async def _closed_without_frame(self, turn: TurnRow, target: TgTarget) -> bool:
        """The stream ended with no outcome of its own: the turn row tells it."""
        async with SessionLocal() as db:
            closed = await turn_service.get_by_id(db, turn.id)
        if closed is None or closed.status not in TURN_TERMINAL_STATUSES:
            return False
        if closed.status is TurnStatus.COMPLETED:
            await self._stored_reply(target, closed)
        elif closed.status is TurnStatus.CANCELLED:
            await send_plain(self._bot, target, _STOPPED_TEXT)
        elif closed.status is TurnStatus.FAILED:
            await self._failed(
                target, closed, closed.error_code or CodexErrorCode.STREAM_DROPPED, ""
            )
        return True


async def send_outcome(turn_id: int, send: Callable[[], Awaitable[object]]) -> Shown:
    """Sends a turn's outcome, waiting out flood limits and network trouble.

    `send` returning False means the turn had no outcome to send yet.
    """
    for attempt in range(_SEND_ATTEMPTS):
        try:
            if await send() is False:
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
