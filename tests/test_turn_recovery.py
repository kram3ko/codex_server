from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.models import TurnStatus
from app.services.codex.sidecar import SidecarName
from app.services.codex.snapshot import CodexTurnSnapshot
from app.services.turns import recovery
from app.services.turns.schemas import TurnRow


def _turn_row(**overrides) -> TurnRow:
    now = datetime.now(UTC)
    fields = dict(
        id=1,
        chat_id=2,
        user_id=3,
        user_message_id=4,
        assistant_message_id=None,
        status=TurnStatus.RUNNING,
        codex_thread_id="thread",
        codex_turn_id="turn",
        sidecar=SidecarName.ADMIN,
        stream_key="turn:1:events",
        error_code=None,
        error_detail=None,
        last_event_id=None,
        heartbeat_at=now,
        completed_at=None,
        created_at=now,
        updated_at=now,
    )
    fields.update(overrides)
    return TurnRow(**fields)


@pytest.fixture
def orphan(monkeypatch):
    @asynccontextmanager
    async def session():
        yield AsyncMock()

    client = AsyncMock()

    @asynccontextmanager
    async def connection(is_admin):
        assert is_admin
        yield client

    monkeypatch.setattr(recovery, "SessionLocal", session)
    monkeypatch.setattr(recovery.turn_service, "get_by_id", AsyncMock(return_value=_turn_row()))
    monkeypatch.setattr(recovery.lease, "acquire", AsyncMock(return_value=True))
    monkeypatch.setattr(recovery.lease, "release", AsyncMock())
    monkeypatch.setattr(recovery.locks, "release_active", AsyncMock())
    monkeypatch.setattr(recovery.rate_limit, "release_bound_turn", AsyncMock())
    monkeypatch.setattr(recovery, "one_shot_client", connection)
    monkeypatch.setattr(recovery, "persist_recovered_turn", AsyncMock(return_value=True))
    return client


async def test_orphan_waits_for_codex_then_recovers(orphan):
    orphan.probe_turn_status.side_effect = ["inProgress", "completed"]
    orphan.read_turn.return_value = CodexTurnSnapshot(id="turn", status="completed")
    assert not await recovery.recover_turn(1)
    orphan.read_turn.assert_not_awaited()
    recovery.persist_recovered_turn.assert_not_awaited()
    recovery.locks.release_active.assert_not_awaited()
    recovery.rate_limit.release_bound_turn.assert_not_awaited()
    assert await recovery.recover_turn(1)
    orphan.read_turn.assert_awaited_once_with("thread", "turn")
    recovery.persist_recovered_turn.assert_awaited_once()
    recovery.locks.release_active.assert_awaited_once_with(2, 1)
    recovery.rate_limit.release_bound_turn.assert_awaited_once_with(1)
    assert recovery.lease.release.await_count == 2


async def test_unknown_codex_status_is_left_for_a_later_sweep(orphan):
    orphan.probe_turn_status.return_value = "paused"
    assert not await recovery.recover_turn(1)
    orphan.read_turn.assert_not_awaited()
    recovery.persist_recovered_turn.assert_not_awaited()


async def test_network_failure_preserves_recoverable_turn(orphan):
    orphan.probe_turn_status.side_effect = TimeoutError()
    assert not await recovery.recover_turn(1)
    recovery.persist_recovered_turn.assert_not_awaited()
    recovery.locks.release_active.assert_not_awaited()
    recovery.lease.release.assert_awaited_once()


async def test_recovery_does_not_take_over_live_worker(orphan):
    recovery.lease.acquire.return_value = False
    assert not await recovery.recover_turn(1)
    orphan.probe_turn_status.assert_not_awaited()


async def test_missing_turn_reports_failure_instead_of_staying_busy(orphan, monkeypatch):
    orphan.probe_turn_status.return_value = None
    finalize = AsyncMock(return_value=True)
    monkeypatch.setattr(recovery.turn_service, "finalize_once", finalize)
    assert await recovery.recover_turn(1)
    assert finalize.await_args.kwargs["error_code"] == "codex_turn_missing"


@pytest.mark.parametrize(
    ("queued_for_s", "failed"),
    [
        (recovery.settings.TURN_QUEUE_GRACE_S / 2, False),
        (recovery.settings.TURN_QUEUE_GRACE_S + 1, True),
    ],
)
async def test_queued_turn_fails_only_after_grace(orphan, monkeypatch, queued_for_s, failed):
    queued = _turn_row(
        status=TurnStatus.STARTING,
        codex_thread_id=None,
        codex_turn_id=None,
        heartbeat_at=datetime.now(UTC) - timedelta(seconds=queued_for_s),
    )
    monkeypatch.setattr(recovery.turn_service, "get_by_id", AsyncMock(return_value=queued))
    finalize = AsyncMock(return_value=True)
    monkeypatch.setattr(recovery.turn_service, "finalize_once", finalize)
    assert await recovery.recover_turn(1) is failed
    orphan.probe_turn_status.assert_not_awaited()
    if failed:
        assert finalize.await_args.kwargs["error_code"] == "orphan_before_start"
    else:
        finalize.assert_not_awaited()
