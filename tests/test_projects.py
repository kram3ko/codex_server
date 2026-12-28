"""`Projects`: which folders can be picked, and the folder a chat works in."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import create_autospec

import pytest

from app.services.codex.client import CodexClient
from app.services.projects.service import Projects, UnknownProject, project_cwd, related_note

ROOT = "/home/codex/projects"
HOME = "/home/codex/workspace"


def _projects(entries: list[dict[str, Any]]) -> tuple[Projects, CodexClient]:
    client = create_autospec(CodexClient, instance=True)
    client.call.return_value = {"entries": entries}

    @asynccontextmanager
    async def open_client() -> AsyncIterator[CodexClient]:
        yield client

    return Projects(open_client, ROOT), client


def _entry(name: str, *, folder: bool = True) -> dict[str, Any]:
    return {"fileName": name, "isDirectory": folder, "isFile": not folder}


async def test_only_visible_folders_are_offered_in_name_order() -> None:
    projects, client = _projects(
        [_entry("checker"), _entry(".git"), _entry("notes.txt", folder=False), _entry("CashFlow")]
    )

    assert await projects.list() == ["CashFlow", "checker"]
    client.call.assert_awaited_once_with("fs/readDirectory", {"path": ROOT})


async def test_a_name_that_is_not_a_project_is_refused() -> None:
    projects, _ = _projects([_entry("CashFlow")])

    with pytest.raises(UnknownProject):
        await projects.choose("CashFlow", ["../etc"])


async def test_the_working_project_is_not_repeated_among_the_others() -> None:
    projects, _ = _projects([_entry("checker-backend"), _entry("checker-frontend")])

    chosen = await projects.choose(
        "checker-backend", ["checker-frontend", "checker-backend", "checker-frontend"]
    )

    assert chosen == ("checker-backend", ["checker-frontend"])


def test_codex_is_told_where_the_other_projects_are() -> None:
    note = related_note(["checker-frontend"], root=ROOT)

    assert f"- {ROOT}/checker-frontend" in note
    assert "no other projects" in related_note([], root=ROOT)


@pytest.mark.parametrize(
    ("project", "cwd"), [("CashFlow", f"{ROOT}/CashFlow"), (None, HOME), ("", HOME)]
)
def test_a_chat_works_in_its_project_or_in_codex_server(project: str | None, cwd: str) -> None:
    assert project_cwd(project, root=ROOT, home=HOME) == cwd
