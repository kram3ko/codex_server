"""`ChatProjects.assign`: saving a chat's projects and marking a live thread to be told."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.services.chats.service import ChatService
from app.services.projects.assign import ChatProjects, ProjectsBusy
from app.services.projects.service import Projects
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock

CHAT_ID = 4


class _Session:
    def __init__(self) -> None:
        self.execute = AsyncMock()
        self.commit = AsyncMock()

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Parts:
    def __init__(
        self, *, thread: str | None = "thread-1", busy: bool = False, in_call: bool = False
    ) -> None:
        self.session = _Session()
        self.projects = create_autospec(Projects, instance=True)
        self.projects.choose.side_effect = lambda project, related: (project, list(related))
        self.chats = create_autospec(ChatService, instance=True)
        self.chats.get.return_value = SimpleNamespace(
            project=None, related_projects=[], codex_thread_id=thread
        )
        self.turns = create_autospec(TurnService, instance=True)
        self.turns.get_active_for_chat.return_value = SimpleNamespace(id=9) if busy else None
        self.calls = create_autospec(CallLock, instance=True)
        self.calls.held.return_value = in_call
        self.assigner = ChatProjects(
            lambda: self.session, self.projects, self.chats, self.turns, self.calls
        )


async def test_a_change_on_a_live_thread_is_saved_and_marked_to_be_told() -> None:
    parts = _Parts()

    await parts.assigner.assign(CHAT_ID, "checker-backend", ["checker-frontend"])

    parts.chats.set_projects.assert_awaited_once_with(
        parts.session, CHAT_ID, "checker-backend", ["checker-frontend"], tell_thread=True
    )
    parts.session.commit.assert_awaited_once()


async def test_a_chat_without_a_thread_needs_no_telling() -> None:
    parts = _Parts(thread=None)

    await parts.assigner.assign(CHAT_ID, "checker-backend", [])

    parts.chats.set_projects.assert_awaited_once_with(
        parts.session, CHAT_ID, "checker-backend", [], tell_thread=False
    )


async def test_the_same_choice_changes_nothing() -> None:
    parts = _Parts()

    await parts.assigner.assign(CHAT_ID, None, [])

    parts.chats.set_projects.assert_not_awaited()


@pytest.mark.parametrize(("busy", "in_call"), [(True, False), (False, True)])
async def test_projects_wait_for_a_running_reply_or_call(busy: bool, in_call: bool) -> None:
    parts = _Parts(busy=busy, in_call=in_call)

    with pytest.raises(ProjectsBusy):
        await parts.assigner.assign(CHAT_ID, "checker-backend", [])

    parts.chats.set_projects.assert_not_awaited()
