from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import Update
from redis.exceptions import RedisError

from app.tg.dedupe import UpdateDeduper


def update(update_id: int) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": 1,
                "date": datetime.now(UTC),
                "chat": {"id": 1, "type": "private"},
                "text": "hi",
            },
        }
    )


def bot_data() -> dict:
    bot = MagicMock()
    bot.id = 7
    return {"bot": bot}


async def test_second_delivery_is_dropped():
    redis = AsyncMock()
    redis.set.side_effect = [True, None]
    handler = AsyncMock(return_value="handled")
    deduper = UpdateDeduper(redis, ttl_s=60)
    assert await deduper(handler, update(5), bot_data()) == "handled"
    assert await deduper(handler, update(5), bot_data()) is None
    handler.assert_awaited_once()
    redis.set.assert_awaited_with("tg:update:7:5", "1", ex=60, nx=True)


async def test_redis_outage_fails_open():
    redis = AsyncMock()
    redis.set.side_effect = RedisError("down")
    handler = AsyncMock()
    await UpdateDeduper(redis, ttl_s=60)(handler, update(5), bot_data())
    handler.assert_awaited_once()


@pytest.mark.integration
async def test_distinct_updates_pass_and_repeat_is_blocked(redis_client):
    handler = AsyncMock()
    deduper = UpdateDeduper(redis_client, ttl_s=60)
    await deduper(handler, update(1), bot_data())
    await deduper(handler, update(2), bot_data())
    await deduper(handler, update(1), bot_data())
    assert handler.await_count == 2
    assert await redis_client.ttl("tg:update:7:1") > 0
