"""Sends held messages once Codex can take them again.

A chat is held while its sidecar's limit is spent or nobody is signed in.
The worker sleeps until the soonest reset, or until a limit or a sign-in
changes, so nothing is looked at while nothing can go.
"""

import asyncio
from datetime import UTC, datetime

import structlog
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.limit import UsageLimits
from app.services.message_queue.drain import QueueDrain, SendOutcome

log = structlog.get_logger(__name__)

_RELISTEN_SECONDS = 5.0


class HeldRelease:
    def __init__(self, limits: UsageLimits, drain: QueueDrain) -> None:
        self._limits = limits
        self._drain = drain

    async def run(self) -> None:
        while True:
            try:
                async with self._limits.listen() as changes:
                    while True:
                        await self.release_due()
                        await changes.next(await self._until_next_reset())
            except RedisError, OSError:
                log.warning("usage_limit_changes_lost")
                await asyncio.sleep(_RELISTEN_SECONDS)

    async def release_due(self) -> None:
        """Lets go every chat whose sidecar can take work. A chat that cannot
        send just now is held again and tried on the next change."""
        released = await self._limits.released()
        for sidecar, chat_id in released:
            # Let go first: a limit hit again meanwhile holds the chat anew
            # inside `send_next`.
            try:
                await self._limits.let_go(sidecar, chat_id)
                outcome = await self._drain.send_next(chat_id)
            except SQLAlchemyError, RedisError, OSError:
                log.exception("usage_limit_release_failed", chat_id=chat_id)
                outcome = SendOutcome.REFUSED
            if outcome is SendOutcome.REFUSED:
                await self._hold_again(sidecar, chat_id)

    async def _until_next_reset(self) -> float | None:
        reset = await self._limits.next_reset()
        if reset is None:
            return None
        return max(0.0, (reset - datetime.now(UTC)).total_seconds())

    async def _hold_again(self, sidecar: SidecarName, chat_id: int) -> None:
        try:
            await self._limits.hold(sidecar, chat_id)
        except RedisError:
            log.exception("usage_limit_hold_again_failed", chat_id=chat_id)
