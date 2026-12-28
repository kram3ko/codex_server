"""Giving a chat its projects, and telling a thread already under way.

A running thread keeps the instructions it was started with, so a change
is written into it once, as a developer note, instead of being repeated
with every turn.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.chats.gate import hold_chat
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.transport import AppServerError
from app.services.projects.service import Projects, project_cwd, related_note
from app.services.turns.service import TurnService

_CHANGED_NOTE = "This chat's projects changed. Working folder: {cwd}. {related}"

log = structlog.get_logger(__name__)


class ProjectsBusy(Exception):
    """A reply is running in the chat; its projects change once it ends."""


class ChatProjects:
    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        projects: Projects,
        chats: ChatService,
        turns: TurnService,
        open_thread: Callable[[int, int], AbstractAsyncContextManager[CodexClient]],
        root: str,
        home: str,
    ) -> None:
        self._sessions = sessions
        self._projects = projects
        self._chats = chats
        self._turns = turns
        self._open_thread = open_thread
        self._root = root
        self._home = home

    async def assign(
        self, chat_id: int, user_id: int, project: str | None, related: Sequence[str]
    ) -> None:
        project, others = await self._projects.choose(project, related)
        async with self._sessions() as db:
            await hold_chat(db, chat_id)
            if await self._turns.get_active_for_chat(db, chat_id) is not None:
                raise ProjectsBusy("wait for the reply to finish")
            chat = await self._chats.get(db, chat_id)
            if chat is None or (chat.project, list(chat.related_projects)) == (project, others):
                return
            thread_id = chat.codex_thread_id
            await self._chats.set_projects(db, chat_id, project, others)
            await db.commit()
        # After the commit: the thread is opened from the saved chat.
        if thread_id is not None:
            await self._tell_thread(chat_id, user_id, project, others)

    async def _tell_thread(
        self, chat_id: int, user_id: int, project: str | None, related: list[str]
    ) -> None:
        note = _CHANGED_NOTE.format(
            cwd=project_cwd(project, root=self._root, home=self._home),
            related=related_note(related, root=self._root),
        )
        item = {
            "type": "message",
            "role": "developer",
            "content": [{"type": "input_text", "text": note}],
        }
        try:
            async with self._open_thread(chat_id, user_id) as client:
                await client.inject_history([item])
        except AppServerError as exc:
            # The choice is saved either way; a new thread starts with it.
            log.warning("chat_projects_note_failed", chat_id=chat_id, error=str(exc))
