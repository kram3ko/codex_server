"""`redis.asyncio.Redis.eval` is stubbed as `Awaitable[T] | T`, so pyright picks
the sync overload and rejects the await; this pins the call to the awaitable one."""

from collections.abc import Awaitable
from typing import Any, cast

from redis.asyncio import Redis


async def eval_script(redis: Redis, script: str, num_keys: int, *args: Any) -> Any:
    return await cast("Awaitable[Any]", redis.eval(script, num_keys, *args))
