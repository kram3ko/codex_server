"""A reply spoken after its text is out, kept with the message.

Started in the background once the turn has told its clients it is done.
When the reply was spoken live, its samples make the file; otherwise the
final text is spoken whole. A failure costs only the voice; whoever waits
for it learns either way.
"""

from collections.abc import AsyncIterator

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm.attributes import flag_modified

from app.db.base import SessionLocal
from app.models import Message
from app.services import chat_activity
from app.services.tts.base import AudioEncoding, SpeechSynthesisError
from app.services.tts.default import spoken_replies, tts_service
from app.services.tts.encode import encode_pcm
from app.services.tts.live import LiveSpeech
from app.services.uploads.default import upload_service

log = structlog.get_logger(__name__)


async def attach_tts_to_message(
    message_id: int,
    final_text: str,
    chat_id: int,
    user_id: int,
    live: LiveSpeech | None = None,
) -> None:
    tts_upload_id: int | None = None
    try:
        tts_upload_id = await _synthesize_reply(final_text, chat_id, user_id, live)
        if tts_upload_id is not None:
            await _attach(message_id, tts_upload_id)
    except (OSError, SQLAlchemyError, BotoCoreError, ClientError) as exc:
        log.warning("tts_attach_failed", message_id=message_id, error=str(exc))
        tts_upload_id = None
    try:
        await spoken_replies.settle(message_id, tts_upload_id)
    except (RedisError, OSError) as exc:
        log.warning("tts_settle_failed", message_id=message_id, error=str(exc))
    if tts_upload_id is not None:
        await chat_activity.publish_message_changed(user_id, chat_id, message_id)


async def _attach(message_id: int, tts_upload_id: int) -> None:
    async with SessionLocal() as db:
        msg = await db.scalar(select(Message).where(Message.id == message_id))
        if msg is None:
            return
        meta = dict(msg.meta or {})
        existing = list(meta.get("audio_upload_ids", []))
        existing.append(tts_upload_id)
        meta["audio_upload_ids"] = existing
        msg.meta = meta
        flag_modified(msg, "meta")
        await db.commit()


async def _synthesize_reply(
    text: str, chat_id: int, user_id: int, live: LiveSpeech | None
) -> int | None:
    if not tts_service.enabled:
        return None
    try:
        samples = await live.finish(text) if live is not None else None
        if samples is not None:
            data = await encode_pcm(samples, tts_service.sample_rate, AudioEncoding.OGG_OPUS)
        else:
            data = await tts_service.synthesize(text, AudioEncoding.OGG_OPUS)
    except SpeechSynthesisError as exc:
        log.warning("tts_failed", chat_id=chat_id, error=str(exc)[:200])
        return None

    async def _one_chunk() -> AsyncIterator[bytes]:
        yield data

    async with SessionLocal() as db:
        upload = await upload_service.persist_chunks(
            db,
            user_id=user_id,
            chat_id=chat_id,
            filename="reply.ogg",
            mime="audio/ogg",
            chunks=_one_chunk(),
        )
        await db.commit()
        await db.refresh(upload)
    return upload.id
