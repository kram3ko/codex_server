"""Telegram messages read into what a turn needs: text and stored uploads.

Text, captions and transcripts of voice, audio and video notes make the
text; every photo, file and recording is stored once in MinIO and passed on
by its upload id. The turn core decides from there what Codex sees (inline
images, files in the workspace), the same as for the panel.

In a forum topic every message points at the topic's first message as if
answering it; only a real answer to another message is taken as a quote.
"""

import mimetypes
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from typing import Any

import structlog
from aiogram.types import Message
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import SessionLocal
from app.services.stt.base import STTBackend
from app.services.uploads.default import upload_service

log = structlog.get_logger(__name__)

# A video note is kept as the recording of what was said, and played as one.
_VIDEO_NOTE_MIME = "audio/mp4"


class UploadTooLarge(Exception):
    def __init__(self, size: int, limit: int) -> None:
        super().__init__(f"attachment {size} bytes exceeds {limit}")
        self.size = size
        self.limit = limit


class TgMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(description="Text, caption and transcripts.")
    upload_ids: tuple[int, ...] = Field(description="Stored photos, files and recordings.")
    quoted_text: str | None = Field(
        default=None, description="Text of the message the user answered, if any."
    )
    reply_to_message_id: int | None = Field(
        default=None, description="Telegram id of the message the user answered."
    )

    @property
    def empty(self) -> bool:
        return not self.text and not self.upload_ids


async def read_message(
    message: Message,
    transcriber: STTBackend,
    *,
    db_user_id: int,
    db_chat_id: int,
    max_upload_bytes: int | None = None,
    album_messages: tuple[Message, ...] = (),
) -> TgMessage:
    messages = album_messages or (message,)
    reply = next((answered for item in messages if (answered := quoted_message(item))), None)
    for item in messages:
        _ensure_size(item, max_upload_bytes)
    if reply is not None:
        _ensure_size(reply, max_upload_bytes)
    parts = [
        await _read_one(item, transcriber, db_user_id=db_user_id, db_chat_id=db_chat_id)
        for item in messages
    ]
    current = TgMessage(
        text="\n\n".join(part.text for part in parts if part.text),
        upload_ids=tuple(upload_id for part in parts for upload_id in part.upload_ids),
    )
    if reply is None:
        return current
    quoted = await _read_one(
        reply.as_(message.bot), transcriber, db_user_id=db_user_id, db_chat_id=db_chat_id
    )
    return current.model_copy(
        update={
            "upload_ids": quoted.upload_ids + current.upload_ids,
            "reply_to_message_id": reply.message_id,
            "quoted_text": quoted.text,
        }
    )


def quoted_message(message: Message) -> Message | None:
    """The message the user answered; not the topic's first message, which
    every message in a topic points at."""
    reply = message.reply_to_message
    if reply is None:
        return None
    if message.is_topic_message and reply.message_id == message.message_thread_id:
        return None
    if reply.forum_topic_created is not None:
        return None
    return reply


async def _read_one(
    message: Message,
    transcriber: STTBackend,
    *,
    db_user_id: int,
    db_chat_id: int,
) -> TgMessage:
    if message.chat is None:
        return TgMessage(text="", upload_ids=())
    text = (message.caption or message.text or "").strip()
    upload_ids: list[int] = []

    async def keep(media: Any, mime: str, filename: str) -> None:
        buf = await _download_to_buf(message, media)
        upload_ids.append(
            await _persist_buf(
                buf, filename=filename, mime=mime, user_id=db_user_id, chat_id=db_chat_id
            )
        )

    async def hear(media: Any, mime: str, filename: str, label: str) -> None:
        nonlocal text
        heard, upload_id = await _transcribe_and_persist(
            message, media, transcriber, mime, filename, db_user_id, db_chat_id
        )
        text = _merge_text(text, heard, label=label)
        if upload_id is not None:
            upload_ids.append(upload_id)

    if message.photo:
        await keep(message.photo[-1], "image/jpeg", _default_filename("image/jpeg"))
    document = message.document
    if document is not None:
        mime_type = document.mime_type
        file_name = document.file_name
        if is_audio_document(mime_type, file_name):
            mime = mime_type or (mimetypes.guess_type(file_name or "")[0] or "audio/mpeg")
            name = file_name or f"document{_guess_ext(mime, None, '.mp3')}"
            await hear(document, mime, name, "Audio transcript")
        else:
            mime = mime_type or (
                mimetypes.guess_type(file_name or "")[0] or "application/octet-stream"
            )
            await keep(document, mime, file_name or f"document{_guess_ext(mime, None, '.bin')}")
    if message.voice:
        await hear(message.voice, "audio/ogg", "voice.ogg", "Voice transcript")
    if message.video_note:
        await hear(message.video_note, _VIDEO_NOTE_MIME, "video_note.mp4", "Voice transcript")
    if message.audio:
        mime = message.audio.mime_type or "audio/mpeg"
        ext = _guess_ext(mime, message.audio.file_name, ".mp3")
        await hear(message.audio, mime, f"audio{ext}", "Audio transcript")
    return TgMessage(text=text, upload_ids=tuple(upload_ids))


async def _transcribe_and_persist(
    message: Message,
    media: Any,
    transcriber: STTBackend,
    mime: str,
    filename: str,
    user_id: int,
    chat_id: int,
) -> tuple[str, int | None]:
    """Download → upload to MinIO + transcribe; both from the same BytesIO.

    Returns (transcript, upload_id). `upload_id` may be None if MinIO push fails —
    we still want the transcript even if persistence flopped."""
    buf = await _download_to_buf(message, media)
    try:
        upload_id = await _persist_buf(
            buf, filename=filename, mime=mime, user_id=user_id, chat_id=chat_id
        )
    except (OSError, SQLAlchemyError, BotoCoreError, ClientError) as exc:
        log.warning("tg_media_persist_failed", filename=filename, error=str(exc))
        upload_id = None
    transcript = await transcriber.transcribe(buf, filename)
    return transcript, upload_id


def _ensure_size(message: Message, limit: int | None) -> None:
    """Перевірка до download: TG віддає `file_size` у метаданих вкладення."""
    if limit is None:
        return
    media_items = (
        message.photo[-1] if message.photo else None,
        message.document,
        message.voice,
        message.video_note,
        message.audio,
    )
    for media in media_items:
        size = getattr(media, "file_size", None)
        if size is not None and size > limit:
            raise UploadTooLarge(size, limit)


async def _download_to_buf(message: Message, media: Any) -> BytesIO:
    bot = message.bot
    if bot is None:
        raise RuntimeError("aiogram Message without bot context")
    buf = BytesIO()
    await bot.download(media, destination=buf)
    buf.seek(0)
    return buf


async def _persist_buf(
    buf: BytesIO,
    *,
    filename: str,
    mime: str,
    user_id: int,
    chat_id: int,
) -> int:
    """Push BytesIO to MinIO via upload_service; returns Upload.id."""
    data = buf.getvalue()

    async def _one_chunk() -> AsyncIterator[bytes]:
        yield data

    async with SessionLocal() as db:
        upload = await upload_service.persist_chunks(
            db,
            user_id=user_id,
            chat_id=chat_id,
            filename=filename,
            mime=mime,
            chunks=_one_chunk(),
        )
        await db.commit()
        await db.refresh(upload)
    return upload.id


def _default_filename(mime: str) -> str:
    ext = mimetypes.guess_extension(mime) or ".bin"
    return f"tg_media{ext}"


def _merge_text(existing: str, incoming: str, *, label: str | None = None) -> str:
    incoming = incoming.strip()
    if not incoming:
        return existing
    if label:
        incoming = f"{label}:\n{incoming}"
    if existing:
        return f"{existing}\n\n{incoming}"
    return incoming


def is_audio_document(mime_type: str | None, file_name: str | None) -> bool:
    if mime_type and mime_type.startswith("audio/"):
        return True
    if file_name:
        guessed, _ = mimetypes.guess_type(file_name)
        return bool(guessed and guessed.startswith("audio/"))
    return False


def _guess_ext(mime_type: str | None, file_name: str | None, default: str) -> str:
    if file_name:
        suffix = Path(file_name).suffix
        if suffix:
            return suffix
    if mime_type:
        ext = mimetypes.guess_extension(mime_type)
        if ext:
            return ext
    return default
