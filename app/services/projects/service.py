"""Which folder a chat's Codex works in, and the projects there are to pick from.

The projects live in the admin Codex container, not in this one, so Codex
itself lists them.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import PurePosixPath

from app.services.codex.client import CodexClient
from app.services.codex.shared import Method

_HIDDEN_PREFIX = "."


# Codex keeps earlier instructions in the thread, so an empty list is said
# out loud; otherwise a project dropped from the chat would still be "known".
_NO_RELATED_NOTE = "This chat works only in its working folder; no other projects are linked to it."
_CHANGED_NOTE = "This chat's projects changed. Working folder: {cwd}. {related}"
_RELATED_NOTE = (
    "Besides the working folder, this chat works with these projects; read and "
    "change them whenever the request concerns them:\n{places}"
)


class UnknownProject(Exception):
    """The name is not a folder under the projects root."""


def project_cwd(project: str | None, *, root: str, home: str) -> str:
    """The folder for a chat: its project under `root`, or `home` without one."""
    return str(PurePosixPath(root, project)) if project else home


def related_note(related: Sequence[str], *, root: str) -> str:
    """Tells Codex which other projects the chat works with, or that there are none."""
    if not related:
        return _NO_RELATED_NOTE
    places = "\n".join(f"- {PurePosixPath(root, name)}" for name in related)
    return _RELATED_NOTE.format(places=places)


def changed_note(project: str | None, related: Sequence[str], *, root: str, home: str) -> str:
    """Written into a running thread when the chat's projects changed."""
    return _CHANGED_NOTE.format(
        cwd=project_cwd(project, root=root, home=home), related=related_note(related, root=root)
    )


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

    async def choose(
        self, project: str | None, related: Sequence[str]
    ) -> tuple[str | None, list[str]]:
        """The chat's working project and its other projects, checked to exist.

        The working folder is not listed again among the others.
        """
        project = project or None
        others = [name for name in dict.fromkeys(related) if name != project]
        listed = set(await self.list())
        for name in [*([project] if project else []), *others]:
            if name not in listed:
                raise UnknownProject(f"no project named {name!r}")
        return project, others
