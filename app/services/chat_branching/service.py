"""Fork and revert keep the Codex thread and the stored messages in step.

Codex keeps its own history of a thread; the chat on screen is our copy.
Both are cut at the same turn. When the thread cannot be matched to the
point (it was replaced, or the turn never reached Codex), the chat is left
without a thread and its next turn seeds a new one from the messages.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, ChatSource, Message, MessageRole, Turn, TurnStatus, User, UserRole
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.shared import Method
from app.services.turns.service import TurnService

BRANCH_TITLE_SUFFIX = " · branch"
UNTITLED = "Chat"
_FILE_META_KEYS = ("upload_ids", "file_upload_ids")
_AUDIO_META_KEYS = ("audio_upload_ids",)

type ClientOpener = Callable[[bool], AbstractAsyncContextManager[CodexClient]]


class BranchError(Exception):
    """Nothing was changed."""


class BranchChatMissing(BranchError):
    pass


class BranchBusy(BranchError):
    pass


class BranchPointInvalid(BranchError):
    pass


@dataclass(frozen=True)
class Reverted:
    """The message the chat was taken back to, to be edited and sent again."""

    text: str
    upload_ids: tuple[int, ...]
    audio_upload_ids: tuple[int, ...]


class ChatBranching:
    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        open_client: ClientOpener,
        chats: ChatService,
        turns: TurnService,
    ) -> None:
        self._sessions = sessions
        self._open_client = open_client
        self._chats = chats
        self._turns = turns

    async def fork(self, user: User, chat_id: int, message_id: int) -> Chat:
        """A new chat holding this chat's messages up to and including `message_id`."""
        async with self._sessions() as db:
            source = await self._idle_chat(db, user, chat_id)
            point = await self._message_in(db, chat_id, message_id)
            turn = await self._turn_before(db, chat_id, point.id)
            copied = await self._messages_through(db, chat_id, point.id)

        thread_id: str | None = None
        at = _codex_point(source, turn)
        if at is not None:
            async with self._open_client(self._is_admin(user)) as client:
                await client.load_thread(at.thread_id)
                forked = await client.call(
                    Method.THREAD_FORK, {"threadId": at.thread_id, "lastTurnId": at.turn_id}
                )
            thread_id = forked["thread"]["id"]

        async with self._sessions() as db:
            branch = await self._chats.create_web_chat(db, user.id)
            branch.title = (source.title or UNTITLED) + BRANCH_TITLE_SUFFIX
            branch.codex_thread_id = thread_id
            for message in copied:
                db.add(
                    Message(
                        chat_id=branch.id, role=message.role, text=message.text, meta=message.meta
                    )
                )
            await db.commit()
            await db.refresh(branch)
            return branch

    async def revert(self, user: User, chat_id: int, message_id: int) -> Reverted:
        """Removes the user's message `message_id` and everything after it."""
        async with self._sessions() as db:
            chat = await self._idle_chat(db, user, chat_id)
            point = await self._message_in(db, chat_id, message_id)
            if point.role is not MessageRole.USER:
                raise BranchPointInvalid("a chat goes back to one of the user's messages")
            turn = await db.scalar(
                select(Turn).where(Turn.chat_id == chat_id, Turn.user_message_id == point.id)
            )

        at = _codex_point(chat, turn)
        if at is not None:
            async with self._open_client(self._is_admin(user)) as client:
                await client.load_thread(at.thread_id)
                await client.call(
                    Method.THREAD_REVERT, {"threadId": at.thread_id, "beforeTurnId": at.turn_id}
                )

        async with self._sessions() as db:
            # Turns go first: their link to the user's message cannot be
            # cleared, so the message could not be deleted under them.
            await db.execute(
                delete(Turn).where(Turn.chat_id == chat_id, Turn.user_message_id >= point.id)
            )
            await db.execute(
                delete(Message).where(Message.chat_id == chat_id, Message.id >= point.id)
            )
            if at is None:
                await self._chats.set_codex_thread_id(db, chat_id, None)
            await db.commit()
        return Reverted(
            text=point.text,
            upload_ids=_ids(point.meta, _FILE_META_KEYS),
            audio_upload_ids=_ids(point.meta, _AUDIO_META_KEYS),
        )

    async def _idle_chat(self, db: AsyncSession, user: User, chat_id: int) -> Chat:
        chat = await self._chats.get(db, chat_id)
        if chat is None or chat.user_id != user.id or chat.source is not ChatSource.WEB:
            raise BranchChatMissing("chat not found")
        if await self._turns.get_active_for_chat(db, chat_id) is not None:
            raise BranchBusy("a turn is running in this chat")
        return chat

    @staticmethod
    async def _message_in(db: AsyncSession, chat_id: int, message_id: int) -> Message:
        message = await db.get(Message, message_id)
        if message is None or message.chat_id != chat_id:
            raise BranchPointInvalid("the message is not in this chat")
        return message

    @staticmethod
    async def _turn_before(db: AsyncSession, chat_id: int, message_id: int) -> Turn | None:
        """The turn whose reply ends at or before `message_id`."""
        return await db.scalar(
            select(Turn)
            .where(Turn.chat_id == chat_id, Turn.user_message_id < message_id)
            .order_by(Turn.user_message_id.desc())
            .limit(1)
        )

    @staticmethod
    async def _messages_through(
        db: AsyncSession, chat_id: int, message_id: int
    ) -> Sequence[Message]:
        rows = await db.scalars(
            select(Message)
            .where(Message.chat_id == chat_id, Message.id <= message_id)
            .order_by(Message.id)
        )
        return rows.all()

    @staticmethod
    def _is_admin(user: User) -> bool:
        return user.role == UserRole.ADMIN


@dataclass(frozen=True)
class _CodexPoint:
    thread_id: str
    turn_id: str


def _codex_point(chat: Chat, turn: Turn | None) -> _CodexPoint | None:
    """Where Codex can cut: a finished turn in the chat's current thread."""
    if (
        turn is None
        or turn.codex_turn_id is None
        or turn.codex_thread_id is None
        or turn.codex_thread_id != chat.codex_thread_id
        or turn.status is not TurnStatus.COMPLETED
    ):
        return None
    return _CodexPoint(thread_id=turn.codex_thread_id, turn_id=turn.codex_turn_id)


def _ids(meta: dict[str, Any] | None, keys: tuple[str, ...]) -> tuple[int, ...]:
    if not meta:
        return ()
    return tuple(i for key in keys for i in meta.get(key) or ())
