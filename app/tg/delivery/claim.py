"""Which server process shows a turn: a Redis claim it keeps renewing.

The others wait until the turn is delivered or the claim is let go or
lapses, so a process that died is taken over. Only the holder renews or
releases a claim; a holder whose claim lapsed and was taken learns of it
and stops, so a turn is never shown by two processes at once.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.http_runtime import draining
from app.services.signals import Signal

_KEY = "tg:delivery:{turn_id}"
_RELEASED_CHANNEL = "tg:delivery:released"
_CLAIM_SECONDS = 60
_RENEW_SECONDS = 20.0
_RENEW_IF_HELD = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('expire', KEYS[1], ARGV[2]) end return 0"
)
_RELEASE_IF_HELD = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
)

log = structlog.get_logger(__name__)


class DeliveryClaim:
    def __init__(self, redis: Callable[[], Redis], holder: str) -> None:
        self._redis = redis
        self._holder = holder
        self._released = Signal(redis, _RELEASED_CHANNEL)

    async def take(self, turn_id: int, delivered: Callable[[int], Awaitable[bool]]) -> bool:
        """Claims the turn; False once it is delivered or the server goes down."""
        async with self._released.listen() as released:
            while not draining.is_set():
                if await delivered(turn_id):
                    return False
                if await self._redis().set(
                    _KEY.format(turn_id=turn_id), self._holder, nx=True, ex=_CLAIM_SECONDS
                ):
                    return True
                await released.next(_CLAIM_SECONDS)
        return False

    async def hold(self, turn_id: int) -> None:
        """Renews the claim; returns once another process holds it."""
        while True:
            await asyncio.sleep(_RENEW_SECONDS)
            try:
                renewed = await self._redis().eval(
                    _RENEW_IF_HELD,
                    1,
                    _KEY.format(turn_id=turn_id),
                    self._holder,
                    str(_CLAIM_SECONDS),
                )
            except (RedisError, OSError) as exc:
                # Redis out of reach is not a lost claim; the next renewal tries again.
                log.warning("tg_delivery_claim_renew_failed", turn_id=turn_id, error=str(exc))
                continue
            if not renewed:
                return

    async def release(self, turn_id: int) -> None:
        with contextlib.suppress(RedisError, OSError):
            await self._redis().eval(
                _RELEASE_IF_HELD, 1, _KEY.format(turn_id=turn_id), self._holder
            )
            await self._released.send(str(turn_id))
