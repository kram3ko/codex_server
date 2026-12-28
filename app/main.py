"""FastAPI entrypoint:
- Connect-RPC ASGI mount на /api  (AuthService, HealthService)
- HTTP /health        — службовий (docker healthcheck, без proto/RPC)

HTTP/WS routers живуть в `app/api/`; Connect-RPC services тримаються тут
(тонкий mount). `lifespan` іде раз на HTTP worker (потік зі своїм event loop):
cache, БД, tg_bot і MCP у кожного свої — старт + cleanup.
"""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

import sentry_sdk
import structlog
from fastapi import FastAPI
from sentry_sdk.integrations.asyncio import AsyncioIntegration
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.redis import RedisIntegration
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from app.api.files import router as files_router
from app.api.generated import router as generated_router
from app.api.health import router as health_router
from app.api.settings import router as settings_router
from app.api.tg_webhook import router as tg_webhook_router
from app.api.voice import router as voice_router
from app.config import settings
from app.services.errors.scrub import DATA_COLLECTION, scrub_event

# Init at import time so boot-time errors (alembic, lifespan) are captured.
# Empty DSN → SDK no-op, zero overhead.
if settings.SENTRY_DSN:
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        release=settings.SENTRY_RELEASE or None,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        data_collection=DATA_COLLECTION,
        send_client_reports=False,
        auto_session_tracking=False,
        before_send=scrub_event,
        integrations=[
            StarletteIntegration(),
            FastApiIntegration(),
            AsyncioIntegration(),
            LoggingIntegration(level=None, event_level=logging.ERROR),
            SqlalchemyIntegration(),
            RedisIntegration(),
        ],
    )
from app.db.base import SessionLocal
from app.grpc_generated.codex.v1.admin_connect import AdminServiceASGIApplication
from app.grpc_generated.codex.v1.auth_connect import AuthServiceASGIApplication
from app.grpc_generated.codex.v1.call_connect import CallServiceASGIApplication
from app.grpc_generated.codex.v1.chat_connect import ChatServiceASGIApplication
from app.grpc_generated.codex.v1.codex_connect import CodexServiceASGIApplication
from app.grpc_generated.codex.v1.common_connect import HealthServiceASGIApplication
from app.grpc_generated.codex.v1.event_connect import EventServiceASGIApplication
from app.grpc_generated.codex.v1.message_connect import MessageServiceASGIApplication
from app.grpc_generated.codex.v1.notes_connect import NotesServiceASGIApplication
from app.grpc_generated.codex.v1.queue_connect import QueueServiceASGIApplication
from app.grpc_generated.codex.v1.uploads_connect import UploadsServiceASGIApplication
from app.grpc_generated.codex.v1.user_connect import UserServiceASGIApplication
from app.http_runtime import worker_lifecycle
from app.mcp import mcp_endpoint, mcp_http_app
from app.models import UserRole
from app.rpc.admin import AdminRPC
from app.rpc.auth import AuthRPC
from app.rpc.call import CallRPC
from app.rpc.chat import ChatRPC
from app.rpc.codex import CodexRPC
from app.rpc.event import EventRPC
from app.rpc.health import HealthRPC
from app.rpc.message import MessageRPC
from app.rpc.notes import NotesRPC
from app.rpc.queue import QueueRPC
from app.rpc.router import ConnectRouter
from app.rpc.uploads import UploadsRPC
from app.rpc.user import UserRPC
from app.services.auth.default import auth_service
from app.services.cache.default import binary_cache, cache
from app.services.codex_usage.poller import bootstrap_usage
from app.services.errors.default import bugsink_client
from app.services.http.default import http_client
from app.services.integrations.default import integration_service
from app.services.turns.recovery import lease_expired_listener, reconcile_stale_turns
from app.services.users.default import user_service
from app.tg.service import tg_bot_service
from app.worker import enqueue_broker

log = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # FastMCP lifespan стартує StreamableHTTPSessionManager — обов'язково wrap.
    bot_service = tg_bot_service.current()
    async with worker_lifecycle(), mcp_http_app.current().lifespan(_app):
        log.info("app_startup")
        await _bootstrap_users()
        # Recovery: finalize orphan-turn-и (worker crash без heartbeat).
        stale = await reconcile_stale_turns()
        if stale:
            log.info("app_startup_stale_turns_finalized", count=stale)
        await bot_service.start()
        usage_bootstrap = bootstrap_usage()
        lease_listener_stop = asyncio.Event()
        lease_listener_task = asyncio.create_task(
            lease_expired_listener(lease_listener_stop),
            name="lease-expired-listener",
        )
        try:
            yield
        finally:
            log.info("app_shutdown")
            lease_listener_stop.set()
            lease_listener_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await lease_listener_task
            if not usage_bootstrap.done():
                usage_bootstrap.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await usage_bootstrap
            cancelled = await bot_service.interrupt_active_turns()
            if cancelled:
                log.info("app_shutdown_turns_interrupted", count=cancelled)
            await bot_service.stop()
            tg_bot_service.discard()
            mcp_http_app.discard()
            for scoped in (bugsink_client, http_client, cache, binary_cache):
                client = scoped.discard()
                if client is not None:
                    await client.aclose()
            broker = enqueue_broker.discard()
            if broker is not None:
                await broker.shutdown()
            await SessionLocal.dispose()


async def _bootstrap_users() -> None:
    # Переписати hash якщо .env ADMIN_PASSWORD змінився. TG-ролі синхронізує
    # tg_bot_service при (ре)старті бота — там живе список admin_ids.
    async with SessionLocal() as db:
        await _sync_admin_account(db)
        await db.commit()
        if not await integration_service.list(db):
            await asyncio.to_thread(integration_service.cipher.ensure_key)


async def _sync_admin_account(db) -> None:
    email = settings.ADMIN_EMAIL.strip().lower()
    if not email or not settings.ADMIN_PASSWORD:
        return
    admin = await user_service.get_or_create_by_email(db, email)
    if not await auth_service.verify_password(settings.ADMIN_PASSWORD, admin.password_hash):
        await user_service.set_password_hash(
            db, admin, await auth_service.hash_password(settings.ADMIN_PASSWORD)
        )
        log.info("admin_password_synced", email=admin.email)
    if admin.role != UserRole.ADMIN:
        admin.role = UserRole.ADMIN


app = FastAPI(
    title="Codex API",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS — empty list = same-origin only; cloud deploy виставляє у env.
if settings.CORS_ALLOWED_ORIGINS:
    from fastapi.middleware.cors import CORSMiddleware

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

connect_router = ConnectRouter(
    services=[
        AuthServiceASGIApplication(AuthRPC()),
        AdminServiceASGIApplication(AdminRPC()),
        HealthServiceASGIApplication(HealthRPC()),
        UserServiceASGIApplication(UserRPC()),
        ChatServiceASGIApplication(ChatRPC()),
        CodexServiceASGIApplication(CodexRPC()),
        MessageServiceASGIApplication(MessageRPC()),
        EventServiceASGIApplication(EventRPC()),
        NotesServiceASGIApplication(NotesRPC()),
        QueueServiceASGIApplication(QueueRPC()),
        CallServiceASGIApplication(CallRPC()),
        UploadsServiceASGIApplication(
            UploadsRPC(), read_max_bytes=settings.UPLOAD_MESSAGE_MAX_BYTES
        ),
    ]
)
app.include_router(settings_router)
app.include_router(generated_router)
app.include_router(voice_router)
# Connect-RPC keeps a prefix of its own, so no plain route under /api can be
# taken by the mount, whatever the order they are added in.
app.mount("/api/rpc", connect_router)

# FastMCP streamable-HTTP — URL: /mcp/streamable.
app.mount("/mcp", mcp_endpoint)

app.include_router(health_router)
app.include_router(files_router)
app.include_router(tg_webhook_router)
