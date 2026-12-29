from dataclasses import dataclass

from app.models import Chat


@dataclass(frozen=True)
class TgTarget:
    """Where in Telegram a chat's messages go: the chat, and its topic if any."""

    chat_id: int
    thread_id: int | None

    @classmethod
    def of(cls, chat: Chat) -> TgTarget | None:
        if chat.tg_chat_id is None:
            return None
        return cls(chat_id=chat.tg_chat_id, thread_id=chat.tg_message_thread_id)
