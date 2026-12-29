"""Outgoing helpers for Telegram: send_text + send_attachment + send_voice_reply.

Attachments приходять структурно через `ToolResultEvent.attachments:
tuple[Attachment, ...]` — markdown-парсинг тут не потрібен, рендер шле
бінарне фото/аудіо/файл напряму.
"""

from urllib.parse import urlparse

import structlog
from aiogram import Bot
from aiogram.types import BufferedInputFile, FSInputFile, URLInputFile

from app.services.codex.events import Attachment, AttachmentKind
from app.services.sessions.store import ChatSession
from app.services.tts.base import AudioEncoding, SpeechSynthesisError
from app.services.tts.default import tts_service
from app.services.uploads.default import upload_service
from app.services.uploads.delivery import FileRef
from app.tg.markdown import tg_markdown
from app.utils.paths import resolve_trusted_local_path

log = structlog.get_logger(__name__)

_VOICE_FILENAME = "reply.ogg"


async def send_text(bot: Bot, chat_id: int, text: str, thread_id: int | None = None) -> None:
    for piece in tg_markdown.render_html(text):
        await bot.send_message(chat_id=chat_id, text=piece, message_thread_id=thread_id)


async def send_voice_reply(
    bot: Bot,
    chat_id: int,
    text: str,
    thread_id: int | None = None,
) -> bool:
    """Synthesize `text` via TTS, send as TG voice. Returns False on failure."""
    if not text.strip() or not tts_service.enabled:
        return False
    try:
        voice = await tts_service.synthesize(text, AudioEncoding.OGG_OPUS)
    except SpeechSynthesisError as exc:
        log.warning("tg_tts_failed", chat_id=chat_id, error=str(exc)[:200])
        return False
    await bot.send_voice(
        chat_id=chat_id,
        voice=BufferedInputFile(voice, filename=_VOICE_FILENAME),
        message_thread_id=thread_id,
    )
    return True


async def send_attachment(
    bot: Bot,
    chat_id: int,
    attachment: Attachment,
    thread_id: int | None = None,
    *,
    session: ChatSession,
) -> None:
    if attachment.upload_id is not None:
        ref = FileRef(
            user_id=session.db_user_id, chat_id=session.db_chat_id, upload_id=attachment.upload_id
        )
        upload = await ref.resolve()
        if upload is None:
            raise ValueError("File unavailable in this chat")
        url = await upload_service.presigned_for_upload(upload, public=False)
        file = URLInputFile(url, filename=upload.filename)
    else:
        file = _resolve_input_file(attachment.source)
    caption = tg_markdown.escape(attachment.caption) if attachment.caption else None
    match attachment.kind:
        case AttachmentKind.IMAGE:
            await bot.send_photo(
                chat_id=chat_id, photo=file, caption=caption, message_thread_id=thread_id
            )
        case AttachmentKind.AUDIO:
            await bot.send_audio(
                chat_id=chat_id, audio=file, caption=caption, message_thread_id=thread_id
            )
        case AttachmentKind.FILE:
            await bot.send_document(
                chat_id=chat_id, document=file, caption=caption, message_thread_id=thread_id
            )


def _resolve_input_file(source: str) -> FSInputFile | URLInputFile:
    parsed = urlparse(source)
    if parsed.scheme in {"http", "https"}:
        return URLInputFile(source)
    path = resolve_trusted_local_path(source)
    if path is None:
        # Якщо тулза дала шлях поза trusted root — це баг, не фоллбек'имо.
        raise ValueError(f"untrusted attachment source: {source}")
    return FSInputFile(str(path))
