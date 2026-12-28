from contextlib import AbstractAsyncContextManager

from app.config import settings
from app.db.base import SessionLocal
from app.services.chats.default import chat_service
from app.services.codex.client import CodexClient
from app.services.codex.codex_remote import one_shot_client
from app.services.projects.assign import ChatProjects
from app.services.projects.service import Projects
from app.services.turns.default import turn_service
from app.services.voice_calls.default import call_lock


def _admin_client() -> AbstractAsyncContextManager[CodexClient]:
    return one_shot_client(True)


projects = Projects(_admin_client, settings.CODEX_PROJECTS_DIR)
chat_projects = ChatProjects(SessionLocal, projects, chat_service, turn_service, call_lock)
