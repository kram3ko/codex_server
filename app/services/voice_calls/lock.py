"""One voice call per chat, no text turn while it lasts, and hang-ups from any API process."""

from collections.abc import Callable

from redis.asyncio import Redis

_KEY = "voice_call:{chat_id}"
_HANG_UP_CHANNEL = "voice_call_hang_up:{chat_id}"
_SUBSCRIBED = "message"
# Kept past the call's own limit, so a process that died mid-call frees
# the chat on its own.
_GRACE_SECONDS = 60


class CallLock:
    def __init__(self, redis: Callable[[], Redis], max_seconds: int) -> None:
        self._redis = redis
        self._ttl = max_seconds + _GRACE_SECONDS

    async def acquire(self, chat_id: int) -> bool:
        return bool(await self._redis().set(_KEY.format(chat_id=chat_id), 1, nx=True, ex=self._ttl))

    async def release(self, chat_id: int) -> None:
        await self._redis().delete(_KEY.format(chat_id=chat_id))

    async def held(self, chat_id: int) -> bool:
        return bool(await self._redis().exists(_KEY.format(chat_id=chat_id)))

    async def hang_up(self, chat_id: int) -> None:
        """Reaches the call in whichever API process runs it; with no call on, it goes nowhere."""
        await self._redis().publish(_HANG_UP_CHANNEL.format(chat_id=chat_id), 1)

    async def wait_hang_up(self, chat_id: int) -> None:
        async with self._redis().pubsub() as pubsub:
            await pubsub.subscribe(_HANG_UP_CHANNEL.format(chat_id=chat_id))
            async for message in pubsub.listen():
                if message["type"] == _SUBSCRIBED:
                    return
