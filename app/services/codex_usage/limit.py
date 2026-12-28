"""When Codex says its usage limit is spent, and which chats wait for it.

The limit belongs to a sidecar's account, so every user of that sidecar is
held until it resets. Chats whose messages were held are kept with the time
they may be tried (now, or later for one that could not send) and let go by
the worker, one by one, once the time has passed. Every change to a limit or
a sign-in is signalled, so the worker sleeps until it matters.
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis

from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.service import CodexUsage
from app.services.signals import Listener, Signal

_UNTIL_KEY = "codex:usage:limited:{sidecar}"
_HELD_KEY = "codex:usage:held:{sidecar}"
_CREDITS_KEY = "codex:usage:reset-credits:{sidecar}"
_SIGNED_OUT_KEY = "codex:account:signed-out:{sidecar}"
_SPENT_PERCENT = 100


def limit_reset(usage: CodexUsage | None, *, now: datetime, retry: timedelta) -> datetime:
    """The latest reset among the spent windows; a retry later when none says."""
    windows = [usage.primary, usage.secondary] if usage is not None else []
    resets = [
        window.resets_at
        for window in windows
        if window is not None
        and window.used_percent >= _SPENT_PERCENT
        and window.resets_at is not None
        and window.resets_at > now
    ]
    return max(resets, default=now + retry)


class UsageLimits:
    def __init__(self, redis: Callable[[], Redis], changes: Signal) -> None:
        self._redis = redis
        self._changes = changes

    async def mark(self, sidecar: SidecarName, until: datetime) -> None:
        await self._redis().set(
            _UNTIL_KEY.format(sidecar=sidecar), until.isoformat(), exat=int(until.timestamp()) + 1
        )
        await self._changes.send(sidecar)

    async def until(self, sidecar: SidecarName) -> datetime | None:
        raw = await self._redis().get(_UNTIL_KEY.format(sidecar=sidecar))
        if raw is None:
            return None
        until = datetime.fromisoformat(raw.decode() if isinstance(raw, bytes) else raw)
        return until if until > datetime.now(UTC) else None

    async def clear(self, sidecar: SidecarName) -> None:
        """The limit was lifted early; held chats go out at once."""
        await self._redis().delete(_UNTIL_KEY.format(sidecar=sidecar))
        await self._changes.send(sidecar)

    def listen(self) -> AbstractAsyncContextManager[Listener]:
        """Wakes on any change to a limit or a sign-in."""
        return self._changes.listen()

    async def next_reset(self) -> datetime | None:
        """The soonest time a spent limit resets, if any is spent."""
        resets = [until for sidecar in SidecarName if (until := await self.until(sidecar))]
        return min(resets, default=None)

    async def remember_credits(self, sidecar: SidecarName, count: int) -> None:
        # Live rate-limit pushes carry no credits, so the last full read is kept.
        await self._redis().set(_CREDITS_KEY.format(sidecar=sidecar), count)

    async def credits(self, sidecar: SidecarName) -> int:
        raw = await self._redis().get(_CREDITS_KEY.format(sidecar=sidecar))
        return int(raw) if raw is not None else 0

    async def mark_signed_out(self, sidecar: SidecarName) -> None:
        """No account on the sidecar: held messages wait for a sign-in, not a reset."""
        await self._redis().set(_SIGNED_OUT_KEY.format(sidecar=sidecar), 1)
        await self._changes.send(sidecar)

    async def mark_signed_in(self, sidecar: SidecarName) -> None:
        # Seen on every account read; only a real change wakes the worker.
        if await self._redis().delete(_SIGNED_OUT_KEY.format(sidecar=sidecar)):
            await self._changes.send(sidecar)

    async def held_back(self, sidecar: SidecarName) -> bool:
        """Codex cannot take work now: its limit is spent or nobody is signed in."""
        if await self.until(sidecar) is not None:
            return True
        return bool(await self._redis().exists(_SIGNED_OUT_KEY.format(sidecar=sidecar)))

    async def hold(
        self, sidecar: SidecarName, chat_id: int, *, not_before: datetime | None = None
    ) -> None:
        """Holds the chat until the sidecar can take work, and not before `not_before`."""
        tried_at = not_before.timestamp() if not_before is not None else 0
        await self._redis().zadd(_HELD_KEY.format(sidecar=sidecar), {str(chat_id): tried_at})

    async def released(self) -> list[tuple[SidecarName, int]]:
        """Chats due now on a sidecar that can take work. Each stays held until
        `let_go`, so one that fails to go out is tried again."""
        now = datetime.now(UTC).timestamp()
        chats: list[tuple[SidecarName, int]] = []
        for sidecar in SidecarName:
            if await self.held_back(sidecar):
                continue
            due = await self._redis().zrangebyscore(_HELD_KEY.format(sidecar=sidecar), 0, now)
            chats += [(sidecar, int(_text(chat_id))) for chat_id in due]
        return chats

    async def next_retry(self) -> datetime | None:
        """The soonest later try of a held chat on a sidecar that can take work."""
        now = datetime.now(UTC).timestamp()
        tries: list[float] = []
        for sidecar in SidecarName:
            if await self.held_back(sidecar):
                continue
            soonest = await self._redis().zrangebyscore(
                _HELD_KEY.format(sidecar=sidecar),
                f"({now}",
                "+inf",
                start=0,
                num=1,
                withscores=True,
            )
            tries += [float(score) for _, score in soonest]
        return datetime.fromtimestamp(min(tries), UTC) if tries else None

    async def let_go(self, sidecar: SidecarName, chat_id: int) -> None:
        await self._redis().zrem(_HELD_KEY.format(sidecar=sidecar), str(chat_id))


def _text(member: object) -> str:
    # The text client hands members back as str; a bytes one would too, decoded.
    return member.decode() if isinstance(member, bytes) else str(member)
