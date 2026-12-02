"""Recover orphaned turns from Codex on lease expiry, startup and periodic sweeps."""

import asyncio
import contextlib
import time
from datetime import UTC, datetime, timedelta

import structlog
from pydantic import ValidationError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db.base import SessionLocal
from app.models import TurnStatus
from app.services import rate_limit
from app.services.cache.default import cache
from app.services.codex.codex_remote import one_shot_client
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError
from app.services.turns import lease, locks
from app.services.turns.default import turn_service
from app.services.turns.result import persist_recovered_turn
from app.services.turns.schemas import TurnRow
from app.services.turns.status_map import CodexTurnStatus, map_codex_turn_status

log = structlog.get_logger(__name__)

# 2 хв — heartbeat 10s × 12 missed; orphan з гарантією, не false-positive.
_STALE_THRESHOLD = timedelta(minutes=2)
_KEYSPACE_EXPIRED_CHANNEL = "__keyevent@0__:expired"
_LEADER_NAME = "lease-expired-listener"
_LEADER_REFRESH_INTERVAL_S = 10.0


async def reconcile_stale_turns() -> int:
    async with SessionLocal() as db:
        stale = await turn_service.find_stale_active(db, _STALE_THRESHOLD)
    finalized = 0
    for turn in stale:
        finalized += await recover_turn(turn.id)
    return finalized


async def reconcile_if_stale(turn: TurnRow) -> bool:
    """Caller-driven check. True якщо turn був stale і finalize-нутий."""
    age = datetime.now(UTC) - turn.heartbeat_at
    if age < _STALE_THRESHOLD:
        return False
    return await recover_turn(turn.id)


async def recover_turn(turn_id: int) -> bool:
    try:
        async with lease.hold(turn_id) as owned:
            return await _recover_owned_turn(turn_id) if owned else False
    except (
        AppServerError,
        OSError,
        TimeoutError,
        ValidationError,
        RedisError,
        SQLAlchemyError,
    ) as exc:
        log.warning("turn_recovery_deferred", turn_id=turn_id, error=str(exc))
        return False


async def _recover_owned_turn(turn_id: int) -> bool:
    async with SessionLocal() as db:
        turn = await turn_service.get_by_id(db, turn_id)
    if turn is None:
        return True
    if turn.status not in (TurnStatus.STARTING, TurnStatus.RUNNING):
        await _release_resources(turn)
        return True
    if turn.codex_thread_id is None or turn.codex_turn_id is None:
        queued_for = datetime.now(UTC) - turn.heartbeat_at
        if queued_for < timedelta(seconds=settings.TURN_QUEUE_GRACE_S):
            return False
        return await _fail_orphan(
            turn, "orphan_before_start", "worker stopped before Codex turn started"
        )
    async with asyncio.timeout(settings.TURN_RECOVERY_PROBE_TIMEOUT_S):
        async with one_shot_client(turn.sidecar == SidecarName.ADMIN) as client:
            status = await client.probe_turn_status(turn.codex_thread_id, turn.codex_turn_id)
            if status == CodexTurnStatus.IN_PROGRESS:
                log.info("turn_recovery_still_running", turn_id=turn.id)
                return False
            if status is not None and map_codex_turn_status(status) is None:
                log.warning("turn_recovery_unknown_status", turn_id=turn.id, status=status)
                return False
            snapshot = (
                None
                if status is None
                else await client.read_turn(turn.codex_thread_id, turn.codex_turn_id)
            )
    if snapshot is None:
        return await _fail_orphan(
            turn, "codex_turn_missing", "saved turn was not found in Codex history"
        )
    changed = await persist_recovered_turn(turn.id, snapshot)
    if changed:
        await _release_resources(turn)
        log.info("turn_result_recovered", turn_id=turn.id, status=snapshot.status)
    return changed


async def _release_resources(turn: TurnRow) -> None:
    await rate_limit.release_bound_turn(turn.id)
    await locks.release_active(turn.chat_id, turn.id)


async def _fail_orphan(turn: TurnRow, code: str, detail: str) -> bool:
    async with SessionLocal() as db:
        changed = await turn_service.finalize_once(
            db,
            turn.id,
            TurnStatus.FAILED,
            error_code=code,
            error_detail=detail,
        )
        await db.commit()
    if changed:
        await _release_resources(turn)
    return changed


async def _consume_expired_events(stop: asyncio.Event, holder: str) -> None:
    pubsub = cache.current().pubsub()
    await pubsub.subscribe(_KEYSPACE_EXPIRED_CHANNEL)
    log.info("lease_expired_listener_started", holder=holder)
    refresh_task = asyncio.create_task(
        _refresh_leadership(stop, holder),
        name="lease-listener-leader-refresh",
    )
    try:
        next_sweep = time.monotonic() + settings.TURN_RECOVERY_INTERVAL_S
        while True:
            if stop.is_set() or refresh_task.done():
                break
            msg = await pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=min(settings.TURN_RECOVERY_INTERVAL_S, _LEADER_REFRESH_INTERVAL_S),
            )
            if time.monotonic() >= next_sweep:
                try:
                    await reconcile_stale_turns()
                except RedisError, SQLAlchemyError:
                    log.exception("turn_recovery_sweep_failed")
                next_sweep = time.monotonic() + settings.TURN_RECOVERY_INTERVAL_S
            if msg is None:
                continue
            if msg.get("type") != "message":
                continue
            key = msg.get("data")
            if isinstance(key, bytes):
                key = key.decode("utf-8", errors="ignore")
            if not isinstance(key, str):
                continue
            turn_id = lease.turn_id_from_key(key)
            if turn_id is None:
                continue
            await recover_turn(turn_id)
    finally:
        refresh_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await refresh_task
        with contextlib.suppress(Exception):
            await pubsub.unsubscribe(_KEYSPACE_EXPIRED_CHANNEL)
        with contextlib.suppress(Exception):
            await pubsub.aclose()


async def _wait_or_timeout(stop: asyncio.Event, seconds: float) -> bool:
    """True якщо stop set-нувся, False якщо вичерпали timeout."""
    try:
        async with asyncio.timeout(seconds):
            await stop.wait()
    except TimeoutError:
        return False
    return True


async def _refresh_leadership(stop: asyncio.Event, holder: str) -> None:
    """Тримає leader-lease свіжим поки listener активний; exit-ить якщо
    Redis втратив наш holder (тоді consume-loop завершиться по `done`)."""
    while not stop.is_set():
        if await _wait_or_timeout(stop, _LEADER_REFRESH_INTERVAL_S):
            return
        if not await lease.refresh_leader(_LEADER_NAME, holder):
            log.warning("lease_listener_leadership_lost", holder=holder)
            return


async def lease_expired_listener(stop: asyncio.Event) -> None:
    """Recover expired leases and periodically recheck orphaned Codex turns.

    Singleton по cluster через Redis leader-lock — gunicorn workers ділять
    одну підписку, інакше N дублюючих finalize-attempt'ів. `notify-keyspace-events Ex`
    у Redis (compose-командою) — обов'язкова умова."""
    holder = lease.worker_id()
    backoff = 1.0
    while not stop.is_set():
        if not await lease.acquire_leader(_LEADER_NAME, holder):
            if await _wait_or_timeout(stop, _LEADER_REFRESH_INTERVAL_S):
                return
            continue
        try:
            await _consume_expired_events(stop, holder)
            backoff = 1.0
        except (RedisError, OSError, SQLAlchemyError) as exc:
            if stop.is_set():
                break
            log.warning("lease_expired_listener_reconnect", error=str(exc), backoff_s=backoff)
            await _wait_or_timeout(stop, backoff)
            backoff = min(backoff * 2, 30.0)
        finally:
            await lease.release_leader(_LEADER_NAME, holder)
    log.info("lease_expired_listener_stopped", holder=holder)
