from contextlib import AbstractAsyncContextManager

from app.config import settings
from app.services.codex.client import CodexClient
from app.services.codex.codex_remote import one_shot_client
from app.services.projects.service import Projects


def _admin_client() -> AbstractAsyncContextManager[CodexClient]:
    return one_shot_client(True)


projects = Projects(_admin_client, settings.CODEX_PROJECTS_DIR)
