"""TaskIQ broker для durable turn execution.

`codex-worker` контейнер запускає `taskiq worker app.worker:broker
app.services.turns.tasks --workers 2 --ack-type when_executed`. Web container
залишається тонким — `RunTurn` RPC робить `execute_turn.kiq(turn.id)` і tail-ить
per-turn Redis stream.

Idempotency: `execute_turn` перевіряє `turn.status in TERMINAL` на старті і
return-ає no-op. Worker crash → at-least-once redelivery → safe replay.

Liveness: per-process background-loop пише `worker:heartbeat:{HOSTNAME}` у
Redis з TTL > interval. `app.healthcheck_worker` читає цей ключ для compose
healthcheck → autoheal ловить hung-worker без exit.
"""

import asyncio
import contextlib
import os

import structlog
from redis.exceptions import RedisError
from taskiq import TaskiqEvents
from taskiq_redis import RedisStreamBroker

from app.config import settings
from app.utils.loop_scoped import LoopScoped

log = structlog.get_logger(__name__)

WORKER_HEARTBEAT_KEY_PREFIX = "worker:heartbeat:"
_WORKER_HEARTBEAT_INTERVAL_S = 30
_WORKER_HEARTBEAT_TTL_S = 90


def _build_broker() -> RedisStreamBroker:
    return RedisStreamBroker(
        url=settings.REDIS_URL, socket_timeout=settings.REDIS_SOCKET_TIMEOUT_SECONDS
    )


broker = _build_broker()

# The API only enqueues. Its workers are threads with a loop each, and a
# broker's Redis pool belongs to one loop — so each loop kicks through its own.
enqueue_broker = LoopScoped(_build_broker)


def worker_heartbeat_key() -> str:
    return f"{WORKER_HEARTBEAT_KEY_PREFIX}{os.getenv('HOSTNAME', 'unknown')}:{os.getpid()}"


def worker_heartbeat_pattern() -> str:
    return f"{WORKER_HEARTBEAT_KEY_PREFIX}{os.getenv('HOSTNAME', 'unknown')}:*"


async def _worker_heartbeat_loop() -> None:
    from app.services.cache.default import cache

    key = worker_heartbeat_key()
    while True:
        try:
            await cache.current().set(key, "alive", ex=_WORKER_HEARTBEAT_TTL_S)
        except RedisError as exc:
            log.warning("worker_heartbeat_publish_failed", error=str(exc))
        try:
            await asyncio.sleep(_WORKER_HEARTBEAT_INTERVAL_S)
        except asyncio.CancelledError:
            return


# Module-level mutable container замість `global` — ruff PLW0603 не любить
# `global` statement, а dict-attribute mutation його обходить чисто.
_runtime: dict[str, asyncio.Task[None] | None] = {"heartbeat": None}


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _start_worker_heartbeat(_state: object) -> None:
    task = _runtime["heartbeat"]
    if task is None or task.done():
        _runtime["heartbeat"] = asyncio.create_task(
            _worker_heartbeat_loop(), name="worker-heartbeat"
        )


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _stop_worker_heartbeat(_state: object) -> None:
    task = _runtime["heartbeat"]
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        _runtime["heartbeat"] = None
    from app.services.cache.default import cache
    from app.services.http.default import http_client
    from app.services.turns import lease

    # Graceful release всіх lease-ів цього процесу до того як SIGKILL прилетить
    # після drain timeout. Без цього running-turn'и завершуються як `lease_expired`
    # замість чистого re-delivery.
    released = await lease.release_all_local()
    if released:
        log.info("worker_leases_released_on_shutdown", count=released)

    with contextlib.suppress(RedisError):
        await cache.current().delete(worker_heartbeat_key())

    outbound = http_client.discard()
    if outbound is not None:
        await outbound.aclose()
