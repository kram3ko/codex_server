"""Who acts in a Telegram update, and in which stored chat.

Resolved anew from the sender of every message and button press, never from
whoever wrote in the chat first: in a group many people share one topic, and
each is checked with their own rights.
"""

from dataclasses import dataclass

from aiogram.types import Message
from aiogram.types import User as TgUser

from app.db.base import SessionLocal
from app.models import Chat, User, UserRole
from app.services.chats.service import ChatService
from app.services.codex.sidecar import SidecarName
from app.services.users.service import UserService


def topic_key(message: Message) -> tuple[int, int | None]:
    """The Telegram chat and topic; a reply outside a forum is no topic."""
    thread_id = message.message_thread_id if message.is_topic_message else None
    return message.chat.id, thread_id


@dataclass(frozen=True)
class TgActor:
    user: User
    chat: Chat

    @property
    def is_admin(self) -> bool:
        return self.user.role == UserRole.ADMIN

    @property
    def owns_chat(self) -> bool:
        return self.chat.user_id == self.user.id

    @property
    def may_manage_chat(self) -> bool:
        """Changing the chat itself (its thread, history, projects) is its owner's or an admin's."""
        return self.owns_chat or self.is_admin

    @property
    def sidecar(self) -> SidecarName:
        return SidecarName.for_admin(self.is_admin)


class TgActors:
    def __init__(self, users: UserService, chats: ChatService) -> None:
        self._users = users
        self._chats = chats

    async def of(self, message: Message, sender: TgUser) -> TgActor:
        """The sender and the chat of the topic `message` is in."""
        tg_chat_id, thread_id = topic_key(message)
        async with SessionLocal() as db:
            user = await self._users.get_or_create_by_tg(
                db, sender.id, sender.full_name or sender.username
            )
            chat = await self._chats.get_or_create_for_tg(db, user.id, tg_chat_id, thread_id)
            await db.commit()
        return TgActor(user=user, chat=chat)
