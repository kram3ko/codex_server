"""Finds the turns Telegram has to show and hands each to the follower.

A turn of a Telegram chat may be started by the bot, by the queue or after
a limit resets; every start is announced, and the watcher follows each one.
On start it also picks up every recent turn the delivery ledger does not
hold as delivered, including those that began and ended while no bot was
running.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import structlog
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.services.cache.default import cache
from app.services.chat_activity import TURN_STARTS_CHANNEL
from app.services.signals import Signal
from app.tg.delivery.follower import TurnFollower
from app.tg.delivery.ledger import DeliveryLedger

_RELISTEN_SECONDS = 5.0

log = structlog.get_logger(__name__)


class TurnWatcher:
    def __init__(self, follower: TurnFollower, ledger: DeliveryLedger) -> None:
        self._follower = follower
        self._ledger = ledger
        self._starts = Signal(cache.current, TURN_STARTS_CHANNEL)
        self._following: dict[int, asyncio.Task[None]] = {}

    async def run(self) -> None:
        while True:
            try:
                async with self._starts.listen() as starts:
                    for turn_id in await self._left_undelivered():
                        self._follow(turn_id)
                    while True:
                        payload = await starts.next(None)
                        if payload:
                            self._follow(int(payload))
            except RedisError, SQLAlchemyError, OSError:
                log.exception("tg_turn_watch_lost")
                await asyncio.sleep(_RELISTEN_SECONDS)

    async def stop(self) -> None:
        for task in list(self._following.values()):
            task.cancel()
        await asyncio.gather(*self._following.values(), return_exceptions=True)
        self._following.clear()

    def _follow(self, turn_id: int) -> None:
        if turn_id in self._following:
            return
        task = asyncio.create_task(self._follower.follow(turn_id), name=f"tg-turn:{turn_id}")
        self._following[turn_id] = task
        task.add_done_callback(lambda _: self._following.pop(turn_id, None))

    async def _left_undelivered(self) -> list[int]:
        # Older turns are past the point where a late answer still helps.
        since = datetime.now(UTC) - timedelta(seconds=settings.TURN_STREAM_TTL_S)
        return await self._ledger.undelivered(since)
