import asyncio

import orjson
from aiogram.types import Message
from redis.asyncio import Redis

from app.services.cache.lua import eval_script

_ADD = """
local now = redis.call('TIME')
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2], '_updated', now[1]*1000 + math.floor(now[2]/1000))
redis.call('PEXPIRE', KEYS[1], ARGV[3])
"""
_TAKE = """
local updated = redis.call('HGET', KEYS[1], '_updated')
if not updated then return {0} end
local now = redis.call('TIME')
local remaining = tonumber(ARGV[1]) - (now[1]*1000 + math.floor(now[2]/1000) - tonumber(updated))
if remaining > 0 then return {1, remaining} end
redis.call('HDEL', KEYS[1], '_updated')
local items = redis.call('HVALS', KEYS[1])
redis.call('DEL', KEYS[1])
return {2, unpack(items)}
"""


class AlbumCollector:
    def __init__(self, redis: Redis, *, delay_s: float) -> None:
        self._redis = redis
        self._delay_ms = max(1, round(delay_s * 1000))

    async def collect(self, message: Message) -> tuple[Message, ...] | None:
        if message.media_group_id is None:
            return (message,)
        sender = message.from_user.id if message.from_user else 0
        bot_id = message.bot.id if message.bot else 0
        key = (
            f"tg:album:{bot_id}:{message.chat.id}:{message.message_thread_id}:"
            f"{sender}:{message.media_group_id}"
        )
        payload = orjson.dumps(message.model_dump(mode="json", exclude_none=True))
        await eval_script(
            self._redis, _ADD, 1, key, message.message_id, payload, max(60_000, self._delay_ms * 10)
        )
        delay_ms = self._delay_ms
        while True:
            await asyncio.sleep(delay_ms / 1000)
            result = await eval_script(self._redis, _TAKE, 1, key, self._delay_ms)
            if result[0] == 0:
                return None
            if result[0] == 1:
                delay_ms = result[1]
                continue
            messages = [
                Message.model_validate(orjson.loads(item), context={"bot": message.bot})
                for item in result[1:]
            ]
            return tuple(sorted(messages, key=lambda item: item.message_id))
