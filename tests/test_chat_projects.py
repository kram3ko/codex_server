"""`ChatProjects.assign`: saving a chat's projects and telling its live thread once."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.projects.assign import ChatProjects, ProjectsBusy
from app.services.projects.service import Projects
from app.services.turns.service import TurnService

CHAT_ID = 4
USER_ID = 1
ROOT = "/home/codex/projects"
HOME = "/home/codex/workspace"


class _Session:
    def __init__(self) -> None:
        self.execute = AsyncMock()
        self.commit = AsyncMock()

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Parts:
    def __init__(self, *, thread: str | None = "thread-1", busy: bool = False) -> None:
        self.session = _Session()
        self.projects = create_autospec(Projects, instance=True)
        self.projects.choose.side_effect = lambda project, related: (project, list(related))
        self.chats = create_autospec(ChatService, instance=True)
        self.chats.get.return_value = SimpleNamespace(
            project=None, related_projects=[], codex_thread_id=thread
        )
        self.turns = create_autospec(TurnService, instance=True)
        self.turns.get_active_for_chat.return_value = SimpleNamespace(id=9) if busy else None
        self.client = create_autospec(CodexClient, instance=True)
        self.opened: list[tuple[int, int]] = []

        @asynccontextmanager
        async def open_thread(chat_id: int, user_id: int) -> AsyncIterator[CodexClient]:
            self.opened.append((chat_id, user_id))
            yield self.client

        self.assigner = ChatProjects(
            lambda: self.session, self.projects, self.chats, self.turns, open_thread, ROOT, HOME
        )


async def test_a_change_is_saved_and_written_into_the_live_thread_once() -> None:
    parts = _Parts()

    await parts.assigner.assign(CHAT_ID, USER_ID, "checker-backend", ["checker-frontend"])

    parts.chats.set_projects.assert_awaited_once_with(
        parts.session, CHAT_ID, "checker-backend", ["checker-frontend"]
    )
    parts.session.commit.assert_awaited_once()
    (items,) = parts.client.inject_history.await_args.args
    note = items[0]["content"][0]["text"]
    assert items[0]["role"] == "developer"
    assert f"{ROOT}/checker-backend" in note
    assert f"{ROOT}/checker-frontend" in note


async def test_a_chat_without_a_thread_gets_its_projects_when_one_starts() -> None:
    parts = _Parts(thread=None)

    await parts.assigner.assign(CHAT_ID, USER_ID, "checker-backend", [])

    parts.chats.set_projects.assert_awaited_once()
    assert parts.opened == []


async def test_the_same_choice_changes_nothing() -> None:
    parts = _Parts()

    await parts.assigner.assign(CHAT_ID, USER_ID, None, [])

    parts.chats.set_projects.assert_not_awaited()
    assert parts.opened == []


async def test_projects_wait_for_a_running_reply() -> None:
    parts = _Parts(busy=True)

    with pytest.raises(ProjectsBusy):
        await parts.assigner.assign(CHAT_ID, USER_ID, "checker-backend", [])

    parts.chats.set_projects.assert_not_awaited()
