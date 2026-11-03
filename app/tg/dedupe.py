"""Telegram re-sends an update when the webhook answer is slow; the bot answers
only after the whole turn, so without this guard a long turn runs twice."""

from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update
from redis.asyncio import Redis
from redis.exceptions import RedisError

log = structlog.get_logger(__name__)

_KEY_PREFIX = "tg:update:"


class UpdateDeduper(BaseMiddleware):
    def __init__(self, redis: Redis, *, ttl_s: float) -> None:
        self._redis = redis
        self._ttl_s = max(1, round(ttl_s))

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Update) and not await self._first_delivery(event, data):
            log.info("tg_update_duplicate_dropped", update_id=event.update_id)
            return None
        return await handler(event, data)

    async def _first_delivery(self, update: Update, data: dict[str, Any]) -> bool:
        bot = data.get("bot")
        key = f"{_KEY_PREFIX}{bot.id if bot is not None else 0}:{update.update_id}"
        try:
            return bool(await self._redis.set(key, "1", ex=self._ttl_s, nx=True))
        except RedisError as exc:
            log.warning("tg_update_dedupe_unavailable", error=str(exc))
            return True
