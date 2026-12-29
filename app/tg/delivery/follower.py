"""One turn of a Telegram chat, read from its stream and shown in the chat.

The worker runs the turn; this only reads what it publishes, the same frames
the panel reads. One process at a time shows a turn, under a claim
(`claim.py`); what reached the chat is kept in Postgres (`ledger.py`); the
outcome goes out part by part, so a retry repeats nothing (`outcome.py`).

A failure to post to Telegram is a delivery problem, logged as such; it
never touches the turn. Progress that fails to show is skipped. A showing
Telegram could not take is tried again a few times; past that the turn
stays undelivered and the next start tries it once more.
"""

import asyncio
import contextlib

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.http_runtime import draining
from app.models import Chat, ChatSource, Message
from app.services.codex.events import NoticeKind
from app.services.codex.review import REVIEW_META_KEY
from app.services.turns.default import turn_service, turn_stream
from app.services.turns.schemas import TurnRow
from app.tg.delivery.claim import DeliveryClaim
from app.tg.delivery.ledger import DeliveryLedger
from app.tg.delivery.outcome import Parts, Shown, TurnOutcome, send_outcome
from app.tg.delivery.output import send_plain
from app.tg.delivery.progress import TurnProgressReporter
from app.tg.delivery.target import TgTarget
from app.tg.questions import show_questions

_SHOW_ATTEMPTS = 3
_SHOW_RETRY_PAUSE_SECONDS = 30.0
_AUDIO_KEY = "audio_upload_ids"
_NOTICE_TEXTS: dict[str, str] = {
    NoticeKind.REROUTED: "🔀 Codex сменил модель: {text}",
    NoticeKind.WARNING: "⚠️ {text}",
}

log = structlog.get_logger(__name__)


class TurnFollower:
    def __init__(
        self, bot: Bot, claim: DeliveryClaim, ledger: DeliveryLedger, outcome: TurnOutcome
    ) -> None:
        self._bot = bot
        self._claim = claim
        self._ledger = ledger
        self._outcome = outcome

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
            while await self._claim.take(turn_id, self._ledger.is_delivered):
                shown = await self._show_claimed(turn, target, voice=voice, review=review)
                if shown is not Shown.UNSENT:
                    return
                if await self._ledger.failed_attempt(turn_id) >= _SHOW_ATTEMPTS:
                    log.error("tg_delivery_postponed", turn_id=turn_id)
                    return
                await asyncio.sleep(_SHOW_RETRY_PAUSE_SECONDS)
        except RedisError, SQLAlchemyError, OSError:
            log.exception("tg_delivery_failed", turn_id=turn_id)

    async def _show_claimed(
        self, turn: TurnRow, target: TgTarget, *, voice: bool, review: bool
    ) -> Shown:
        """Shows the turn while the claim holds; a lost claim stops the showing."""
        showing = asyncio.create_task(self._show(turn, target, voice=voice, review=review))
        holding = asyncio.create_task(self._claim.hold(turn.id), name=f"tg-claim:{turn.id}")
        try:
            await asyncio.wait({showing, holding}, return_when=asyncio.FIRST_COMPLETED)
            if not showing.done():
                log.warning("tg_delivery_claim_lost", turn_id=turn.id)
                return Shown.CUT_SHORT
            shown = showing.result()
            if shown is Shown.SETTLED:
                await self._ledger.delivered(turn.id)
            return shown
        finally:
            for task in (showing, holding):
                task.cancel()
            await asyncio.gather(showing, holding, return_exceptions=True)
            await self._claim.release(turn.id)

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
            if outcome is None and draining.is_set():
                return Shown.CUT_SHORT
            streamed = buffer
            ended = outcome

            async def send(parts: Parts) -> bool:
                if ended is None:
                    return await self._outcome.closed(parts, target, turn)
                if ended.HasField("done"):
                    return await self._outcome.reply(
                        parts, target, progress, ended.done, streamed, voice=voice, review=review
                    )
                error = ended.error
                return await self._outcome.failed(parts, target, turn, error.code, error.detail)

            return await send_outcome(self._ledger, turn.id, send)
        finally:
            with contextlib.suppress(TelegramAPIError):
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
            template = _NOTICE_TEXTS.get(event.notice.kind)
            if template is not None:
                await send_plain(self._bot, target, template.format(text=event.notice.text))
        elif kind == "question":
            await show_questions(self._bot, target, turn.id, event.question)
