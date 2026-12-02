"""Event-driven liveness signal for turn-runners.

Worker, який почав виконувати turn, тримає Redis-key `turn:lease:{id}` з
своїм `worker_id` як value і TTL = `LEASE_TTL_S`. Heartbeat-loop рефрешить
TTL, finalize звільняє ключ. Якщо worker крашне без release — TTL спливе,
Redis emit'ить keyspace `expired` event, listener finalize-ить turn у БД.

Це event-driven `reconcile_stale_turns` без поллінгу — sole source of truth
про живість конкретної turn-job, на відміну від `turns.heartbeat_at` яке
може бути освіжене steer-логікою з боку, де реальний worker уже мертвий.
"""

import asyncio
import contextlib
import os
import socket
import uuid
from collections.abc import AsyncIterator

import structlog
from redis.exceptions import RedisError

from app.services.cache.default import cache
from app.services.cache.lua import eval_script
from app.utils.loop_scoped import LoopScoped

log = structlog.get_logger(__name__)

LEASE_TTL_S = 30
LEASE_KEY_PREFIX = "turn:lease:"

_HOST = os.getenv("HOSTNAME") or socket.gethostname()


def _build_holder_id() -> str:
    return f"{_HOST}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


# Holder ID per event loop: hostname + pid + random suffix. HTTP workers are
# threads of one process and TaskIQ workers share the hostname/pid namespace,
# so the suffix is what tells one holder's lease or leader lock from another's.
_HOLDER_IDS = LoopScoped(_build_holder_id)

_REFRESH_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

_RELEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


# Per-process registry активних lease-ів. SIGTERM-handler у `app.worker` обходить
# цей set і робить graceful release — інакше при rebuild/restart worker-а
# turn'и будуть жити з expired-TTL ще ~30с, а юзер побачить `lease_expired`
# finalize замість чистого CANCELLED.
_ACTIVE_LEASES: set[tuple[int, str]] = set()


def lease_key(turn_id: int) -> str:
    return f"{LEASE_KEY_PREFIX}{turn_id}"


def turn_id_from_key(key: str) -> int | None:
    if not key.startswith(LEASE_KEY_PREFIX):
        return None
    try:
        return int(key[len(LEASE_KEY_PREFIX) :])
    except ValueError:
        return None


def worker_id() -> str:
    return _HOLDER_IDS.current()


async def acquire(turn_id: int, holder: str, ttl: int = LEASE_TTL_S) -> bool:
    try:
        ok = bool(await cache.current().set(lease_key(turn_id), holder, ex=ttl, nx=True))
    except RedisError:
        return False
    if ok:
        _ACTIVE_LEASES.add((turn_id, holder))
    return ok


async def refresh(turn_id: int, holder: str, ttl: int = LEASE_TTL_S) -> bool:
    try:
        result = await eval_script(
            cache.current(), _REFRESH_LUA, 1, lease_key(turn_id), holder, ttl
        )
    except RedisError:
        return False
    return bool(result)


async def release(turn_id: int, holder: str) -> bool:
    _ACTIVE_LEASES.discard((turn_id, holder))
    try:
        result = await eval_script(cache.current(), _RELEASE_LUA, 1, lease_key(turn_id), holder)
    except RedisError:
        return False
    return bool(result)


@contextlib.asynccontextmanager
async def hold(turn_id: int) -> AsyncIterator[bool]:
    """The lease only dedupes recovery work; every write behind it is CAS-guarded,
    so a lost lease is logged, never used to cancel the holder at an arbitrary
    await (that could strand Redis resources after a committed finalize)."""
    holder = f"{worker_id()}:{uuid.uuid4().hex}"
    if not await acquire(turn_id, holder, ttl=LEASE_TTL_S):
        yield False
        return
    renewal = asyncio.create_task(_renew(turn_id, holder), name=f"turn-lease-renew:{turn_id}")
    try:
        yield True
    finally:
        renewal.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await renewal
        await release(turn_id, holder)


async def _renew(turn_id: int, holder: str) -> None:
    while True:
        await asyncio.sleep(LEASE_TTL_S / 3)
        if not await refresh(turn_id, holder, ttl=LEASE_TTL_S):
            log.warning("turn_lease_renew_lost", turn_id=turn_id)
            return


async def release_all_local() -> int:
    """Звільняє всі lease-ключі, які тримає цей процес. Викликається з
    WORKER_SHUTDOWN handler-а, щоб graceful-restart worker-а не залишав
    зомбі-lease-ів на TTL-вікно (~30с)."""
    snapshot = list(_ACTIVE_LEASES)
    released = 0
    for turn_id, holder in snapshot:
        try:
            result = await eval_script(cache.current(), _RELEASE_LUA, 1, lease_key(turn_id), holder)
        except RedisError:
            continue
        if result:
            released += 1
        _ACTIVE_LEASES.discard((turn_id, holder))
    return released


async def exists(turn_id: int) -> bool:
    try:
        return bool(await cache.current().exists(lease_key(turn_id)))
    except RedisError:
        return False


# Leader-election lock для singleton background-loop-ів (recovery listener,
# періодичні sweep). gunicorn forkає N worker-процесів, кожен запускає
# lifespan-startup → дублює задачі. Хто перший acquire'ить — той виконує,
# решта поллять до expire і пробують перехопити.
LEADER_TTL_S = 30
LEADER_KEY_PREFIX = "leader:"


def leader_key(name: str) -> str:
    return f"{LEADER_KEY_PREFIX}{name}"


async def acquire_leader(name: str, holder: str, ttl: int = LEADER_TTL_S) -> bool:
    try:
        return bool(await cache.current().set(leader_key(name), holder, ex=ttl, nx=True))
    except RedisError:
        return False


async def refresh_leader(name: str, holder: str, ttl: int = LEADER_TTL_S) -> bool:
    try:
        result = await eval_script(cache.current(), _REFRESH_LUA, 1, leader_key(name), holder, ttl)
    except RedisError:
        return False
    return bool(result)


async def release_leader(name: str, holder: str) -> bool:
    try:
        result = await eval_script(cache.current(), _RELEASE_LUA, 1, leader_key(name), holder)
    except RedisError:
        return False
    return bool(result)
