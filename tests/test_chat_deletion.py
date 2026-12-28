"""`ChatDeletion.delete`: the chat goes, then its Codex thread."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.models import ChatSource, UserRole
from app.services.chat_deletion.service import ChatDeletion, DeletedChatBusy, DeletedChatMissing
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.transport import AppServerError
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock

CHAT_ID = 7
USER = SimpleNamespace(id=3, role=UserRole.ADMIN)


class _Session:
    def __init__(self) -> None:
        self.execute = AsyncMock()
        self.delete = AsyncMock()
        self.commit = AsyncMock()

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Parts:
    def __init__(
        self,
        *,
        thread: str | None = "thread-1",
        owner: int = USER.id,
        busy: bool = False,
        in_call: bool = False,
    ) -> None:
        self.session = _Session()
        self.client = create_autospec(CodexClient, instance=True)
        self.opened_as: list[bool] = []
        self.chat = SimpleNamespace(user_id=owner, source=ChatSource.WEB, codex_thread_id=thread)
        self.chats = create_autospec(ChatService, instance=True)
        self.chats.get.return_value = self.chat
        self.turns = create_autospec(TurnService, instance=True)
        self.turns.get_active_for_chat.return_value = SimpleNamespace(id=9) if busy else None
        self.calls = create_autospec(CallLock, instance=True)
        self.calls.held.return_value = in_call
        self.deletion = ChatDeletion(
            lambda: self.session, self._open, self.chats, self.turns, self.calls
        )

    @asynccontextmanager
    async def _open(self, is_admin: bool):
        self.opened_as.append(is_admin)
        yield self.client


async def test_the_chat_and_its_thread_are_deleted() -> None:
    parts = _Parts()

    await parts.deletion.delete(USER, CHAT_ID)

    parts.session.delete.assert_awaited_once_with(parts.chat)
    parts.session.commit.assert_awaited_once()
    parts.client.call.assert_awaited_once_with("thread/delete", {"threadId": "thread-1"})
    assert parts.opened_as == [True]


async def test_a_chat_without_a_thread_leaves_codex_alone() -> None:
    parts = _Parts(thread=None)

    await parts.deletion.delete(USER, CHAT_ID)

    parts.session.delete.assert_awaited_once_with(parts.chat)
    assert parts.opened_as == []


async def test_a_thread_codex_could_not_drop_still_leaves_the_chat_deleted() -> None:
    parts = _Parts()
    parts.client.call.side_effect = AppServerError(-32600, "no rollout found")

    await parts.deletion.delete(USER, CHAT_ID)

    parts.session.commit.assert_awaited_once()


async def test_someone_elses_chat_is_not_found() -> None:
    parts = _Parts(owner=99)

    with pytest.raises(DeletedChatMissing):
        await parts.deletion.delete(USER, CHAT_ID)

    parts.session.delete.assert_not_awaited()


@pytest.mark.parametrize(("busy", "in_call"), [(True, False), (False, True)])
async def test_a_chat_in_a_reply_or_a_call_is_kept(busy: bool, in_call: bool) -> None:
    parts = _Parts(busy=busy, in_call=in_call)

    with pytest.raises(DeletedChatBusy):
        await parts.deletion.delete(USER, CHAT_ID)

    parts.session.delete.assert_not_awaited()
    assert parts.opened_as == []
