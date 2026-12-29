"""What a turn leaves in a Telegram chat: text, stored files and voice."""

from aiogram import Bot
from aiogram.types import BufferedInputFile, URLInputFile

from app.models import Upload
from app.services.uploads.default import upload_service
from app.tg.delivery.target import TgTarget
from app.tg.markdown import tg_markdown

_VOICE_FILENAME = "reply.ogg"


def text_pieces(markdown: str) -> list[str]:
    """Codex's markdown as the Telegram messages it takes, in order."""
    return tg_markdown.render_html(markdown)


async def send_html(bot: Bot, target: TgTarget, piece: str) -> None:
    await bot.send_message(chat_id=target.chat_id, text=piece, message_thread_id=target.thread_id)


async def send_plain(bot: Bot, target: TgTarget, text: str) -> None:
    """Text of our own, not markdown from Codex."""
    await bot.send_message(
        chat_id=target.chat_id, text=tg_markdown.escape(text), message_thread_id=target.thread_id
    )


async def send_voice(bot: Bot, target: TgTarget, ogg: bytes) -> None:
    await bot.send_voice(
        chat_id=target.chat_id,
        voice=BufferedInputFile(ogg, filename=_VOICE_FILENAME),
        message_thread_id=target.thread_id,
    )


async def send_upload(bot: Bot, target: TgTarget, upload: Upload) -> None:
    """A stored file, as a photo when it is an image and a document otherwise.

    Telegram cannot reach the private storage; the bot fetches it on the way.
    """
    url = await upload_service.presigned_for_upload(upload, public=False)
    file = URLInputFile(url, filename=upload.filename)
    if upload.mime.startswith("image/"):
        await bot.send_photo(chat_id=target.chat_id, photo=file, message_thread_id=target.thread_id)
        return
    await bot.send_document(
        chat_id=target.chat_id, document=file, message_thread_id=target.thread_id
    )
