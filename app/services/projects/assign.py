"""Giving a chat its projects.

A running thread keeps the instructions it was started with, so a change
only marks the chat; the next turn opening the thread tells Codex once.
Nothing here talks to Codex, so a change cannot be half-applied.
"""

from collections.abc import Callable, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.chats.gate import hold_chat
from app.services.chats.service import ChatService
from app.services.projects.service import Projects
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock


class ProjectsBusy(Exception):
    """A reply or a call is on in the chat; its projects change once it ends."""


class ChatProjects:
    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        projects: Projects,
        chats: ChatService,
        turns: TurnService,
        calls: CallLock,
    ) -> None:
        self._sessions = sessions
        self._projects = projects
        self._chats = chats
        self._turns = turns
        self._calls = calls

    async def assign(self, chat_id: int, project: str | None, related: Sequence[str]) -> None:
        project, others = await self._projects.choose(project, related)
        async with self._sessions() as db:
            await hold_chat(db, chat_id)
            if await self._turns.get_active_for_chat(db, chat_id) is not None:
                raise ProjectsBusy("wait for the reply to finish")
            if await self._calls.held(chat_id):
                raise ProjectsBusy("end the voice call first")
            chat = await self._chats.get(db, chat_id)
            if chat is None or (chat.project, list(chat.related_projects)) == (project, others):
                return
            await self._chats.set_projects(
                db, chat_id, project, others, tell_thread=chat.codex_thread_id is not None
            )
            await db.commit()
