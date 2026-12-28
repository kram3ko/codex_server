"""`UsageLimits` against a real Redis-like store, and `limit_reset` on usage snapshots."""

from datetime import UTC, datetime, timedelta

import pytest

from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.limit import UsageLimits, limit_reset
from app.services.codex_usage.service import CodexUsage, UsageWindow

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
        self.sets: dict[str, set[str]] = {}

    async def set(self, key: str, value: str | int, exat: int | None = None) -> None:
        self.values[key] = str(value)

    async def delete(self, key: str) -> None:
        self.values.pop(key, None)

    async def exists(self, key: str) -> int:
        return int(key in self.values)

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def sadd(self, key: str, member: int) -> None:
        self.sets.setdefault(key, set()).add(str(member))

    async def scard(self, key: str) -> int:
        return len(self.sets.get(key, set()))

    async def smembers(self, key: str) -> set[str]:
        return set(self.sets.get(key, set()))

    async def srem(self, key: str, member: int) -> None:
        self.sets.get(key, set()).discard(str(member))


async def test_held_chats_go_only_once_the_limit_has_passed() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis)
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
    limits = UsageLimits(lambda: redis)
    await limits.mark(SidecarName.ADMIN, datetime.now(UTC) + timedelta(hours=1))
    await limits.hold(SidecarName.ADMIN, 7)

    await limits.clear(SidecarName.ADMIN)

    assert await limits.until(SidecarName.ADMIN) is None
    assert await limits.released() == [(SidecarName.ADMIN, 7)]


async def test_reset_credits_are_kept_per_sidecar() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis)

    assert await limits.credits(SidecarName.ADMIN) == 0

    await limits.remember_credits(SidecarName.ADMIN, 2)

    assert await limits.credits(SidecarName.ADMIN) == 2
    assert await limits.credits(SidecarName.GUEST) == 0


async def test_a_signed_out_sidecar_keeps_its_chats_until_someone_signs_in() -> None:
    redis = _Redis()
    limits = UsageLimits(lambda: redis)
    await limits.hold(SidecarName.ADMIN, 7)

    await limits.mark_signed_out(SidecarName.ADMIN)

    assert await limits.held_back(SidecarName.ADMIN) is True
    assert await limits.held_back(SidecarName.GUEST) is False
    assert await limits.released() == []

    await limits.mark_signed_in(SidecarName.ADMIN)

    assert await limits.held_back(SidecarName.ADMIN) is False
    assert await limits.released() == [(SidecarName.ADMIN, 7)]
