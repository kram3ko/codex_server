"""`UsageLimits` against a real Redis-like store, and `limit_reset` on usage snapshots."""

from datetime import UTC, datetime, timedelta
from unittest.mock import create_autospec

import pytest

from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.limit import UsageLimits, limit_reset
from app.services.codex_usage.service import CodexUsage, UsageWindow
from app.services.signals import Signal

NOW = datetime(2026, 12, 28, 20, 0, tzinfo=UTC)
RETRY = timedelta(minutes=15)


def _window(percent: float, hours: int) -> UsageWindow:
    return UsageWindow(
        used_percent=percent, window_minutes=300, resets_at=NOW + timedelta(hours=hours)
    )


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (CodexUsage(primary=_window(100, 2), secondary=_window(40, 90)), NOW + timedelta(hours=2)),
        (
            CodexUsage(primary=_window(100, 2), secondary=_window(100, 90)),
            NOW + timedelta(hours=90),
        ),
        (CodexUsage(primary=_window(70, 2)), NOW + RETRY),
        (None, NOW + RETRY),
    ],
)
def test_the_limit_lasts_until_the_latest_spent_window_resets(
    usage: CodexUsage | None, expected: datetime
) -> None:
    assert limit_reset(usage, now=NOW, retry=RETRY) == expected


class _Redis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.sets: dict[str, dict[str, float]] = {}

    async def set(self, key: str, value: str | int, exat: int | None = None) -> None:
        self.values[key] = str(value)

    async def delete(self, key: str) -> int:
        return 1 if self.values.pop(key, None) is not None else 0

    async def exists(self, key: str) -> int:
        return int(key in self.values)

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def zadd(self, key: str, mapping: dict[str, float]) -> None:
        self.sets.setdefault(key, {}).update(mapping)

    async def zrangebyscore(
        self,
        key: str,
        low: float | str,
        high: float | str,
        start: int | None = None,
        num: int | None = None,
        withscores: bool = False,
    ) -> list:
        def above(score: float) -> bool:
            if isinstance(low, str) and low.startswith("("):
                return score > float(low[1:])
            return score >= float(low)

        top = float("inf") if high == "+inf" else float(high)
        found = sorted(
            (score, member)
            for member, score in self.sets.get(key, {}).items()
            if above(score) and score <= top
        )
        if num is not None:
            found = found[start or 0 : (start or 0) + num]
        return [(member, score) for score, member in found] if withscores else [m for _, m in found]

    async def zrem(self, key: str, member: str) -> None:
        self.sets.get(key, {}).pop(member, None)


async def test_held_chats_go_only_once_the_limit_has_passed() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis, create_autospec(Signal, instance=True))
    later = datetime.now(UTC) + timedelta(hours=1)

    await limits.mark(SidecarName.ADMIN, later)
    await limits.hold(SidecarName.ADMIN, 7)

    assert await limits.until(SidecarName.ADMIN) == later
    assert await limits.released() == []

    await limits.mark(SidecarName.ADMIN, datetime.now(UTC) - timedelta(seconds=1))

    assert await limits.until(SidecarName.ADMIN) is None
    assert await limits.released() == [(SidecarName.ADMIN, 7)]
    # Held until let go, so a chat that failed to go out is tried again.
    assert await limits.released() == [(SidecarName.ADMIN, 7)]

    await limits.let_go(SidecarName.ADMIN, 7)

    assert await limits.released() == []


async def test_a_limit_lifted_early_lets_held_chats_go() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis, create_autospec(Signal, instance=True))
    await limits.mark(SidecarName.ADMIN, datetime.now(UTC) + timedelta(hours=1))
    await limits.hold(SidecarName.ADMIN, 7)

    await limits.clear(SidecarName.ADMIN)

    assert await limits.until(SidecarName.ADMIN) is None
    assert await limits.released() == [(SidecarName.ADMIN, 7)]


async def test_reset_credits_are_kept_per_sidecar() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis, create_autospec(Signal, instance=True))

    assert await limits.credits(SidecarName.ADMIN) == 0

    await limits.remember_credits(SidecarName.ADMIN, 2)

    assert await limits.credits(SidecarName.ADMIN) == 2
    assert await limits.credits(SidecarName.GUEST) == 0


async def test_a_signed_out_sidecar_keeps_its_chats_until_someone_signs_in() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis, create_autospec(Signal, instance=True))
    await limits.hold(SidecarName.ADMIN, 7)

    await limits.mark_signed_out(SidecarName.ADMIN)

    assert await limits.held_back(SidecarName.ADMIN) is True
    assert await limits.held_back(SidecarName.GUEST) is False
    assert await limits.released() == []

    await limits.mark_signed_in(SidecarName.ADMIN)

    assert await limits.held_back(SidecarName.ADMIN) is False
    assert await limits.released() == [(SidecarName.ADMIN, 7)]


async def test_every_change_to_a_limit_or_a_sign_in_wakes_the_worker() -> None:
    redis = _Redis()
    changes = create_autospec(Signal, instance=True)
    limits = UsageLimits(lambda: redis, changes)

    await limits.mark(SidecarName.GUEST, datetime.now(UTC) + timedelta(hours=1))
    await limits.clear(SidecarName.GUEST)
    await limits.mark_signed_out(SidecarName.ADMIN)
    await limits.mark_signed_in(SidecarName.ADMIN)
    await limits.mark_signed_in(SidecarName.ADMIN)
    await limits.hold(SidecarName.ADMIN, 7)

    assert [call.args for call in changes.send.await_args_list] == [
        (SidecarName.GUEST,),
        (SidecarName.GUEST,),
        (SidecarName.ADMIN,),
        (SidecarName.ADMIN,),
    ]


async def test_the_next_reset_is_the_soonest_spent_limit() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis, create_autospec(Signal, instance=True))
    soon = datetime.now(UTC) + timedelta(minutes=10)

    assert await limits.next_reset() is None

    await limits.mark(SidecarName.ADMIN, soon + timedelta(hours=1))
    await limits.mark(SidecarName.GUEST, soon)

    assert await limits.next_reset() == soon


async def test_a_chat_held_for_later_waits_for_its_time() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis, create_autospec(Signal, instance=True))
    later = datetime.now(UTC) + timedelta(minutes=1)

    await limits.hold(SidecarName.GUEST, 8, not_before=later)
    await limits.hold(SidecarName.GUEST, 9)

    assert await limits.released() == [(SidecarName.GUEST, 9)]
    assert await limits.next_retry() == datetime.fromtimestamp(later.timestamp(), UTC)

    await limits.mark_signed_out(SidecarName.GUEST)

    assert await limits.next_retry() is None
