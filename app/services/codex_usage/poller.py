"""Codex rate-limits fan-out через Redis pub/sub.

`account/rateLimits/updated` містить готовий snapshot для live updates.
`account/rateLimits/read` лишається для bootstrap/manual refresh.
"""

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any

import orjson
import structlog
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.config import settings
from app.services.cache.default import cache
from app.services.codex.client import CodexClient
from app.services.codex.jwt import make_ws_token
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError
from app.services.codex_usage.default import codex_usage_service, usage_limits
from app.services.codex_usage.limit import limit_reset
from app.services.codex_usage.service import CodexUsage, ResetOutcome

log = structlog.get_logger(__name__)

_SNAPSHOT_KEY_PREFIX = "codex:usage:snapshot:"
_CHANNEL_PREFIX = "codex:usage:"
# Bootstrap snapshot живе довго: rate-limit вікно primary 5h, secondary
# тиждень — навіть 1h stale на open показує адекватний baseline (актуальне
# значення придет з наступним `account/rateLimits/updated` через pub/sub).
_SNAPSHOT_TTL_S = 3600


def snapshot_key(sidecar: SidecarName) -> str:
    return f"{_SNAPSHOT_KEY_PREFIX}{sidecar}"


def channel_for(sidecar: SidecarName) -> str:
    return f"{_CHANNEL_PREFIX}{sidecar}"


def serialize(usage: CodexUsage) -> bytes:
    return orjson.dumps(usage.model_dump(mode="json"))


def deserialize(raw: bytes | str) -> CodexUsage | None:
    """Lenient: bad payload (corrupted JSON або incompatible schema after
    deploy) повертає None → subscriber пропускає frame, не обриває stream."""
    try:
        payload = orjson.loads(raw)
        return CodexUsage.model_validate(payload)
    except (orjson.JSONDecodeError, ValidationError) as exc:
        log.warning("codex_usage_deserialize_failed", error=str(exc))
        return None


def _client(sidecar: SidecarName) -> CodexClient:
    url = settings.CODEX_CLI_URL if sidecar is SidecarName.ADMIN else settings.CODEX_CLI_GUEST_URL
    queue_max = (
        settings.CODEX_NOTIFICATION_QUEUE_MAX_ADMIN
        if sidecar is SidecarName.ADMIN
        else settings.CODEX_NOTIFICATION_QUEUE_MAX_GUEST
    )
    return CodexClient(
        url=url,
        cwd=settings.CODEX_CWD,
        approval_policy=settings.CODEX_APPROVAL_POLICY,
        sandbox=settings.CODEX_SANDBOX,
        request_timeout=settings.CODEX_REQUEST_TIMEOUT_SECONDS,
        notification_queue_max=queue_max,
        auth_token=make_ws_token(sidecar),
    )


async def _fetch_once(sidecar: SidecarName) -> CodexUsage | None:
    client = _client(sidecar)
    try:
        await client.connect()
        usage = await codex_usage_service.latest(client)
    except (AppServerError, ValidationError, OSError, TimeoutError) as exc:
        log.warning("codex_usage_fetch_failed", sidecar=sidecar, error=str(exc))
        return None
    finally:
        with contextlib.suppress(Exception):
            await client.close()
    if usage is not None:
        try:
            await usage_limits.remember_credits(sidecar, usage.reset_credits)
        except RedisError as exc:
            log.warning("codex_usage_credits_save_failed", sidecar=sidecar, error=str(exc))
    return usage


async def _publish(sidecar: SidecarName, usage: CodexUsage) -> None:
    try:
        until = await usage_limits.until(sidecar)
        credits = await usage_limits.credits(sidecar)
    except RedisError as exc:
        log.warning("codex_usage_limit_read_failed", sidecar=sidecar, error=str(exc))
        until, credits = None, usage.reset_credits
    payload = serialize(usage.model_copy(update={"limited_until": until, "reset_credits": credits}))
    try:
        await cache.current().set(snapshot_key(sidecar), payload, ex=_SNAPSHOT_TTL_S)
        await cache.current().publish(channel_for(sidecar), payload)
    except RedisError as exc:
        log.warning("codex_usage_publish_failed", sidecar=sidecar, error=str(exc))


async def stored(sidecar: SidecarName) -> CodexUsage | None:
    """The last usage read for the sidecar, as every panel last saw it."""
    raw = await cache.current().get(snapshot_key(sidecar))
    return deserialize(raw) if raw is not None else None


async def publish_rate_limits(sidecar: SidecarName, snapshot: dict[str, Any]) -> None:
    try:
        usage = codex_usage_service.from_rate_limits(snapshot)
    except ValidationError as exc:
        log.warning("codex_usage_notification_invalid", sidecar=sidecar, error=str(exc))
        return
    await _publish(sidecar, usage)


async def publish_for(sidecar: SidecarName) -> None:
    usage = await _fetch_once(sidecar)
    if usage is None:
        return
    usage = usage.model_copy(update={"updated_at": datetime.now(UTC)})
    await _publish(sidecar, usage)


async def limit_hit(sidecar: SidecarName) -> datetime:
    """Codex refused for the spent limit: remember until when, and tell every panel."""
    now = datetime.now(UTC)
    usage = await _fetch_once(sidecar)
    until = limit_reset(
        usage, now=now, retry=timedelta(seconds=settings.CODEX_USAGE_LIMIT_RETRY_SECONDS)
    )
    await usage_limits.mark(sidecar, until)
    await _publish(sidecar, usage or CodexUsage(updated_at=now))
    log.info("codex_usage_limit_hit", sidecar=sidecar, until=until.isoformat())
    return until


async def use_reset_credit(sidecar: SidecarName) -> ResetOutcome:
    """Spends one earned credit to lift a spent limit now, and tells every panel."""
    client = _client(sidecar)
    try:
        await client.connect()
        outcome = await codex_usage_service.use_reset_credit(client)
    finally:
        with contextlib.suppress(Exception):
            await client.close()
    if outcome.lifts_limit:
        await usage_limits.clear(sidecar)
    await publish_for(sidecar)
    log.info("codex_usage_reset_credit_used", sidecar=sidecar, outcome=outcome)
    return outcome


async def forget_account(sidecar: SidecarName, *, signed_in: bool) -> None:
    """Another account (or none) took the sidecar: what was known of the old
    one goes, and every panel sees that even if the new one cannot be read.

    Signed out, held messages wait for the next sign-in instead of going to a
    Codex that cannot answer; a sign-in lifts that and the old spent limit.
    """
    try:
        if signed_in:
            await usage_limits.clear(sidecar)
            await usage_limits.mark_signed_in(sidecar)
        else:
            await usage_limits.mark_signed_out(sidecar)
        await usage_limits.remember_credits(sidecar, 0)
        await cache.current().delete(snapshot_key(sidecar))
    except RedisError as exc:
        log.warning("codex_usage_forget_failed", sidecar=sidecar, error=str(exc))
    await _publish(sidecar, CodexUsage(updated_at=datetime.now(UTC)))
    await publish_for(sidecar)


async def _bootstrap_once() -> None:
    for sidecar in SidecarName:
        await publish_for(sidecar)


def bootstrap_usage() -> asyncio.Task[None]:
    """Fire-and-forget startup task. Lifespan тримає reference щоб task
    не GC-нувся до завершення."""
    return asyncio.create_task(_bootstrap_once(), name="codex-usage-bootstrap")
