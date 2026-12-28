"""A nudge between processes over a Redis channel.

Whoever changes something sends a signal; whoever depends on it waits on the
channel instead of re-reading the state on a timer. A listener must be open
before the state is read, or a signal sent in between is missed.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.exceptions import RedisError

from app.config import settings

# A blocking read longer than the socket timeout fails, so a long wait is
# made of shorter reads; an idle read costs Redis nothing.
_READ_SHARE_OF_SOCKET_TIMEOUT = 0.5


class Listener:
    def __init__(self, pubsub: PubSub) -> None:
        self._pubsub = pubsub

    async def next(self, timeout: float | None) -> str | None:
        """The next signal's payload, or None once `timeout` seconds pass."""
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + timeout
        longest_read = settings.REDIS_SOCKET_TIMEOUT_SECONDS * _READ_SHARE_OF_SOCKET_TIMEOUT
        while True:
            left = longest_read if deadline is None else max(0.0, deadline - loop.time())
            message = await self._pubsub.get_message(
                ignore_subscribe_messages=True, timeout=min(left, longest_read)
            )
            if message is not None and message.get("type") == "message":
                return str(message["data"])
            if deadline is not None and loop.time() >= deadline:
                return None


class Signal:
    def __init__(self, redis: Callable[[], Redis], channel: str) -> None:
        self._redis = redis
        self._channel = channel

    async def send(self, payload: str = "") -> None:
        await self._redis().publish(self._channel, payload)

    @asynccontextmanager
    async def listen(self) -> AsyncIterator[Listener]:
        pubsub = self._redis().pubsub()
        await pubsub.subscribe(self._channel)
        try:
            yield Listener(pubsub)
        finally:
            with contextlib.suppress(RedisError, OSError):
                await pubsub.unsubscribe(self._channel)
                await pubsub.aclose()
