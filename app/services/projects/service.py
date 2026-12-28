"""Which folder a chat's Codex works in, and the projects there are to pick from.

The projects live in the admin Codex container, not in this one, so Codex
itself lists them.
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import PurePosixPath

from app.services.codex.client import CodexClient
from app.services.codex.shared import Method

_HIDDEN_PREFIX = "."


class UnknownProject(Exception):
    """The name is not a folder under the projects root."""


def project_cwd(project: str | None, *, root: str, home: str) -> str:
    """The folder for a chat: its project under `root`, or `home` without one."""
    return str(PurePosixPath(root, project)) if project else home


class Projects:
    def __init__(
        self, open_client: Callable[[], AbstractAsyncContextManager[CodexClient]], root: str
    ) -> None:
        self._open_client = open_client
        self._root = root

    async def list(self) -> list[str]:
        async with self._open_client() as client:
            listed = await client.call(Method.FS_READ_DIRECTORY, {"path": self._root})
        names = (
            entry["fileName"]
            for entry in listed["entries"]
            if entry["isDirectory"] and not entry["fileName"].startswith(_HIDDEN_PREFIX)
        )
        return sorted(names, key=str.casefold)

    async def check(self, name: str) -> None:
        if name not in await self.list():
            raise UnknownProject(f"no project named {name!r}")
