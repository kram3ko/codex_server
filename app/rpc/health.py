"""Connect handler для `codex.v1.HealthService.Check` — readiness probe.

Паралельно пінгує Postgres + Redis + Codex sidecar через `asyncio.TaskGroup`,
агрегує результат у єдиний SERVING/NOT_SERVING статус. Дзвінок жорстко
обмежений `settings.HEALTH_PROBE_TIMEOUT_SECONDS` через `asyncio.timeout` —
чорний ящик для docker healthcheck не повинен висіти.

Probes повертають `bool` і самі ловлять свої доменні помилки (вузько). Якщо
вискочить bug-exception у probe — TaskGroup підніме ExceptionGroup; ми
ловимо TimeoutError + ExceptionGroup і повертаємо NOT_SERVING.
"""

import asyncio
import contextlib
from typing import override

import structlog
import websockets
from connectrpc.request import RequestContext
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import common_pb2
from app.grpc_generated.codex.v1.common_connect import HealthService as HealthProtocol
from app.services.cache.default import cache
from app.services.codex.jwt import make_ws_token
from app.services.codex.sidecar import SidecarName

log = structlog.get_logger(__name__)

_SERVING = common_pb2.HealthCheckResponse.SERVING
_NOT_SERVING = common_pb2.HealthCheckResponse.NOT_SERVING


class HealthRPC(HealthProtocol):
    """Probes downstream deps; returns SERVING only when all pass."""

    @override
    async def check(
        self,
        request: common_pb2.HealthCheckRequest,
        ctx: RequestContext,
    ) -> common_pb2.HealthCheckResponse:
        del request, ctx
        results: dict[str, bool] = {}
        timeout_s = settings.HEALTH_PROBE_TIMEOUT_SECONDS
        try:
            async with asyncio.timeout(timeout_s), asyncio.TaskGroup() as tg:
                pg = tg.create_task(_probe_postgres())
                rd = tg.create_task(_probe_redis())
                cx = tg.create_task(_probe_codex_sidecar())
            results = {"postgres": pg.result(), "redis": rd.result(), "codex": cx.result()}
        except TimeoutError:
            log.warning("healthcheck_timeout", timeout_s=timeout_s)

        all_ok = bool(results) and all(results.values())
        log.info("healthcheck_done", **results, serving=all_ok)
        return common_pb2.HealthCheckResponse(status=_SERVING if all_ok else _NOT_SERVING)


async def _probe_postgres() -> bool:
    with contextlib.suppress(SQLAlchemyError, OSError, TimeoutError):
        async with SessionLocal() as db:
            await db.execute(text("SELECT 1"))
        return True
    return False


async def _probe_redis() -> bool:
    with contextlib.suppress(RedisError, OSError, TimeoutError):
        # redis-py типізує ping() як `Awaitable[bool] | bool` (sync/async overload);
        # на async client це завжди awaitable, але pyright не narrowить.
        result = cache.current().ping()
        if asyncio.iscoroutine(result):
            result = await result
        return bool(result)
    return False


async def _probe_codex_sidecar() -> bool:
    """Cheap WS-handshake to confirm sidecar accepts connections.

    0.131+ refuses non-loopback WS без `--ws-auth`, тому probe мусить слати
    JWT bearer у Authorization header (той самий що ганяють CodexClient-и)."""
    token = make_ws_token(SidecarName.ADMIN)
    with contextlib.suppress(websockets.WebSocketException, OSError, TimeoutError):
        async with websockets.connect(
            settings.CODEX_CLI_URL,
            open_timeout=2.0,
            close_timeout=1.0,
            additional_headers={"Authorization": f"Bearer {token}"},
        ):
            pass
        return True
    return False
