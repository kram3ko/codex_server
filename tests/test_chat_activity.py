"""`chat_activity` publishing: what a panel hears about a user's chats."""

from unittest.mock import AsyncMock

import orjson
import pytest

from app.services import chat_activity
from app.services.chat_activity import service


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    client = AsyncMock()
    monkeypatch.setattr(service.cache, "current", lambda: client)
    return client


async def test_a_message_changed_later_names_the_message(redis: AsyncMock) -> None:
    await chat_activity.publish_message_changed(user_id=5, chat_id=7, message_id=91)

    channel, payload = redis.publish.await_args.args
    assert channel == "chat_activity:5"
    assert orjson.loads(payload) == {"chat_id": 7, "kind": "message_changed", "message_id": 91}


async def test_a_turn_ending_names_the_turn(redis: AsyncMock) -> None:
    await chat_activity.publish_turn_ended(user_id=5, chat_id=7, turn_id=3)

    _, payload = redis.publish.await_args.args
    assert orjson.loads(payload) == {"chat_id": 7, "kind": "ended", "turn_id": 3}
