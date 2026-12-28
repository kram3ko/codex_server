"""Deleting a web chat together with its Codex thread.

The chat goes first: a thread Codex failed to drop is only a leftover file,
while a chat whose thread was already gone would answer from an empty past.
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import structlog
import websockets
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ChatSource, User, UserRole
from app.services.chats.gate import hold_chat
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.shared import Method
from app.services.codex.transport import AppServerError
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock

log = structlog.get_logger(__name__)

type ClientOpener = Callable[[bool], AbstractAsyncContextManager[CodexClient]]

_CODEX_ERRORS = (AppServerError, websockets.WebSocketException, OSError, TimeoutError)


class ChatDeletionError(Exception):
    """The chat was not deleted."""


class DeletedChatMissing(ChatDeletionError):
    pass


class DeletedChatBusy(ChatDeletionError):
    pass


class ChatDeletion:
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

    async def delete(self, user: User, chat_id: int) -> None:
        async with self._sessions() as db:
            await hold_chat(db, chat_id)
            chat = await self._chats.get(db, chat_id)
            if chat is None or chat.user_id != user.id or chat.source is not ChatSource.WEB:
                raise DeletedChatMissing("chat not found")
            if await self._turns.get_active_for_chat(db, chat_id) is not None:
                raise DeletedChatBusy("chat has an active turn; interrupt before deleting")
            if await self._calls.held(chat_id):
                raise DeletedChatBusy("end the voice call before deleting the chat")
            thread_id = chat.codex_thread_id
            await db.delete(chat)
            await db.commit()

        if thread_id is not None:
            await self._drop_thread(user.role == UserRole.ADMIN, thread_id)

    async def _drop_thread(self, is_admin: bool, thread_id: str) -> None:
        try:
            async with self._open_client(is_admin) as client:
                await client.call(Method.THREAD_DELETE, {"threadId": thread_id})
        except _CODEX_ERRORS as exc:
            log.warning("codex_thread_delete_failed", thread_id=thread_id, error=str(exc))
