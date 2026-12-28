from contextlib import AbstractAsyncContextManager

from app.config import settings
from app.db.base import SessionLocal
from app.services.chats.default import chat_service
from app.services.codex.client import CodexClient
from app.services.codex.codex_remote import one_shot_client
from app.services.codex.runner import open_codex_turn
from app.services.projects.assign import ChatProjects
from app.services.projects.service import Projects
from app.services.turns.default import turn_service


def _admin_client() -> AbstractAsyncContextManager[CodexClient]:
    return one_shot_client(True)


def _chat_thread(chat_id: int, user_id: int) -> AbstractAsyncContextManager[CodexClient]:
    return open_codex_turn(chat_id, user_id=user_id, is_admin=True)


projects = Projects(_admin_client, settings.CODEX_PROJECTS_DIR)
chat_projects = ChatProjects(
    SessionLocal,
    projects,
    chat_service,
    turn_service,
    _chat_thread,
    settings.CODEX_PROJECTS_DIR,
    settings.CODEX_CWD,
)
