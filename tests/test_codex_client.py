"""`CodexClient.load_thread` — a thread is resumed only when the sidecar lacks it."""

from typing import Any
from unittest.mock import create_autospec

from app.services.codex.client import CodexClient

THREAD = "thread-1"


def _client(loaded: list[str]) -> tuple[CodexClient, list[str]]:
    client = create_autospec(CodexClient, instance=True)
    asked: list[str] = []

    async def call(method: str, params: dict[str, Any]) -> Any:
        asked.append(str(method))
        return {"data": loaded} if method == "thread/loaded/list" else {}

    client.call.side_effect = call
    return client, asked


async def test_a_thread_already_in_memory_is_not_resumed() -> None:
    client, asked = _client(loaded=[THREAD])

    await CodexClient.load_thread(client, THREAD)

    assert asked == ["thread/loaded/list"]


async def test_a_thread_missing_from_memory_is_resumed() -> None:
    client, asked = _client(loaded=[])

    await CodexClient.load_thread(client, THREAD)

    assert asked == ["thread/loaded/list", "thread/resume"]
