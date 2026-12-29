"""Fork and revert keep the Codex thread and the stored messages in step.

Codex keeps its own history of a thread; the chat on screen is our copy.
Both are cut at the same turn. When the thread cannot be matched to the
point (it was replaced, or the turn never reached Codex), the chat is left
without a thread and its next turn seeds a new one from the messages.
"""

from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, Message, MessageRole, Turn, TurnStatus, User, UserRole
from app.models.chat import TITLE_MAX_LENGTH
from app.services.chats.gate import hold_chat
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.shared import Method
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock
from app.services.voice_calls.service import CALL_META_KEY

BRANCH_TITLE_SUFFIX = " · branch"
UNTITLED = "Chat"
_FILE_META_KEYS = ("upload_ids", "file_upload_ids")
_AUDIO_META_KEYS = ("audio_upload_ids",)

type ClientOpener = Callable[[bool], AbstractAsyncContextManager[CodexClient]]
# Makes the chat a branch goes into, given the session and the owner's id.
type BranchOpener = Callable[[AsyncSession, int], Awaitable[Chat]]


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
        calls: CallLock,
    ) -> None:
        self._sessions = sessions
        self._open_client = open_client
        self._chats = chats
        self._turns = turns
        self._calls = calls

    async def fork(
        self,
        user: User,
        chat_id: int,
        message_id: int | None,
        *,
        open_branch: BranchOpener | None = None,
    ) -> Chat:
        """A new chat holding this chat's messages up to and including `message_id`.

        With no message the whole chat is copied. The branch is a new panel
        chat unless `open_branch` makes another one.
        """
        async with self._sessions() as db:
            source = await self._idle_chat(db, user, chat_id)
            point = await self._point(db, chat_id, message_id, MessageRole.ASSISTANT)
            turn = await self._turn_ending_at(db, chat_id, point)
            copied = await self._messages_through(db, chat_id, point.id)

        # Without a Codex cut at this very message the branch starts a new
        # thread, which is filled from the copied messages.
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
            opener = open_branch or self._chats.create_web_chat
            branch = await opener(db, user.id)
            base = (source.title or UNTITLED)[: TITLE_MAX_LENGTH - len(BRANCH_TITLE_SUFFIX)]
            branch.title = base + BRANCH_TITLE_SUFFIX
            branch.codex_thread_id = thread_id
            branch.project = source.project
            branch.related_projects = list(source.related_projects)
            # A forked thread was told the projects of its past; it hears the
            # current ones before its first turn.
            branch.projects_changed = thread_id is not None
            for message in copied:
                db.add(
                    Message(
                        chat_id=branch.id, role=message.role, text=message.text, meta=message.meta
                    )
                )
            await db.commit()
            await db.refresh(branch)
            return branch

    async def revert(self, user: User, chat_id: int, message_id: int | None) -> Reverted:
        """Removes the user's message `message_id` and everything after it.

        With no message the user's last one is taken back.

        The chat stays gated until the history is cut, so no reply or call
        starts on what is being removed.
        """
        async with self._sessions() as db:
            await hold_chat(db, chat_id)
            chat = await self._idle_chat(db, user, chat_id)
            point = await self._point(db, chat_id, message_id, MessageRole.USER)
            if point.role is not MessageRole.USER:
                raise BranchPointInvalid("a chat goes back to one of the user's messages")
            turn = await db.scalar(
                select(Turn).where(Turn.chat_id == chat_id, Turn.user_message_id == point.id)
            )
            reverted = Reverted(
                text=point.text,
                upload_ids=_ids(point.meta, _FILE_META_KEYS),
                audio_upload_ids=_ids(point.meta, _AUDIO_META_KEYS),
            )

            at = _codex_point(chat, turn)
            if at is not None:
                async with self._open_client(self._is_admin(user)) as client:
                    await client.load_thread(at.thread_id)
                    await client.call(
                        Method.THREAD_REVERT,
                        {"threadId": at.thread_id, "beforeTurnId": at.turn_id},
                    )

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
        return reverted

    async def _idle_chat(self, db: AsyncSession, user: User, chat_id: int) -> Chat:
        chat = await self._chats.get(db, chat_id)
        if chat is None or chat.user_id != user.id:
            raise BranchChatMissing("chat not found")
        if await self._turns.get_active_for_chat(db, chat_id) is not None:
            raise BranchBusy("a turn is running in this chat")
        if await self._calls.held(chat_id):
            raise BranchBusy("a voice call is on in this chat")
        return chat

    @classmethod
    async def _point(
        cls, db: AsyncSession, chat_id: int, message_id: int | None, last_of: MessageRole
    ) -> Message:
        """The given message, or else the chat's last: the user's last when `last_of` is USER."""
        if message_id is not None:
            return await cls._message_in(db, chat_id, message_id)
        query = select(Message).where(Message.chat_id == chat_id)
        if last_of is MessageRole.USER:
            query = query.where(Message.role == MessageRole.USER)
        last = await db.scalar(query.order_by(Message.id.desc()).limit(1))
        if last is None:
            raise BranchPointInvalid("the chat has no messages yet")
        return last

    @staticmethod
    async def _message_in(db: AsyncSession, chat_id: int, message_id: int) -> Message:
        message = await db.get(Message, message_id)
        if message is None or message.chat_id != chat_id:
            raise BranchPointInvalid("the message is not in this chat")
        return message

    @staticmethod
    async def _turn_ending_at(db: AsyncSession, chat_id: int, point: Message) -> Turn | None:
        """The turn whose reply ends with `point`; None when `point` is inside or outside one."""
        if point.role is MessageRole.USER:
            return None
        after = await db.scalar(
            select(func.min(Message.id)).where(Message.chat_id == chat_id, Message.id > point.id)
        )
        if after is not None:
            starts_turn = await db.scalar(
                select(Turn.id).where(Turn.chat_id == chat_id, Turn.user_message_id == after)
            )
            if starts_turn is None:
                return None
        turn = await db.scalar(
            select(Turn)
            .where(Turn.chat_id == chat_id, Turn.user_message_id < point.id)
            .order_by(Turn.user_message_id.desc())
            .limit(1)
        )
        if turn is None:
            return None
        # Between that turn's question and `point` only its own reply may lie:
        # a later question or a voice call has no turn and is not in its thread.
        foreign = await db.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.chat_id == chat_id,
                Message.id > turn.user_message_id,
                Message.id <= point.id,
                or_(Message.role == MessageRole.USER, Message.meta.has_key(CALL_META_KEY)),
            )
        )
        return turn if not foreign else None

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
