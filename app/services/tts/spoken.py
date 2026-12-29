"""Whether a reply's spoken copy is ready, for those that send it on.

The worker speaks a reply after its text is saved; Telegram waits for that
to send a voice note. The outcome is kept for a while as well as signalled,
so one who starts waiting late still learns it.
"""

import asyncio
from collections.abc import Callable

from redis.asyncio import Redis

from app.services.signals import Signal

_KEY = "tts:spoken:{message_id}"
_KEEP_SECONDS = 3600
_FAILED = ""


class SpokenReplies:
    def __init__(self, redis: Callable[[], Redis], changes: Signal) -> None:
        self._redis = redis
        self._changes = changes

    async def settle(self, message_id: int, upload_id: int | None) -> None:
        """`upload_id` is the spoken file; None when it could not be made."""
        value = str(upload_id) if upload_id is not None else _FAILED
        await self._redis().set(_KEY.format(message_id=message_id), value, ex=_KEEP_SECONDS)
        await self._changes.send(str(message_id))

    async def wait(self, message_id: int, timeout: float) -> int | None:
        """The spoken file's upload, or None if it failed or took too long."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        async with self._changes.listen() as changes:
            while True:
                outcome = await self._redis().get(_KEY.format(message_id=message_id))
                if outcome is not None:
                    return int(outcome) if outcome != _FAILED else None
                left = deadline - loop.time()
                if left <= 0:
                    return None
                await changes.next(left)
