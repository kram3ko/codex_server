"""Which stored user and chat a Telegram chat or topic stands for, kept in memory.

Turns run in the worker; this only saves a database round trip per message.
"""

import asyncio
from abc import ABC, abstractmethod
from typing import Any

import structlog
from pydantic import BaseModel, ConfigDict, Field

from app.db.base import SessionLocal
from app.services.chats.default import chat_service

log = structlog.get_logger(__name__)


class SessionBootstrap(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    db_user_id: int = Field(description="DB users.id для цієї сесії.")
    db_chat_id: int = Field(description="DB chats.id для цієї сесії.")
    is_admin: bool = Field(description="Який sidecar обслуговує (admin vs guest).")


class ChatSession(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    db_chat_id: int = Field(description="DB chats.id для цього session bucket'у.")
    db_user_id: int = Field(description="DB users.id який володіє чатом.")
    is_admin: bool = Field(description="Sidecar роль (admin/guest).")


class ChatSessionStore[K, B](ABC):
    """Per-surface in-process cache of the id mapping."""

    def __init__(self) -> None:
        self._sessions: dict[K, asyncio.Future[ChatSession]] = {}
        self._lock = asyncio.Lock()

    async def _get_or_open(self, key: K, bootstrap_arg: B) -> ChatSession:
        future, is_creator = await self._claim_slot(key)
        if is_creator:
            await self._fulfil_slot(future, key, bootstrap_arg)
        return await future

    async def get(self, key: K) -> ChatSession | None:
        async with self._lock:
            future = self._sessions.get(key)
        if future is None or not future.done():
            return None
        if future.exception() is not None:
            return None
        return future.result()

    async def reset(self, key: K) -> bool:
        """Drop in-memory session + clear stored Codex thread id."""
        async with self._lock:
            future = self._sessions.pop(key, None)
        if future is None:
            return False
        session = await self._safe_resolve(future)
        if session is None:
            return False
        await self._clear_persisted_thread(session.db_chat_id)
        log.info("chat_session_reset", key=key)
        return True

    async def _claim_slot(self, key: K) -> tuple[asyncio.Future[ChatSession], bool]:
        async with self._lock:
            existing = self._sessions.get(key)
            if existing is not None and not _failed_attempt(existing):
                return existing, False
            future: asyncio.Future[ChatSession] = asyncio.get_running_loop().create_future()
            self._sessions[key] = future
            return future, True

    async def _fulfil_slot(
        self,
        future: asyncio.Future[ChatSession],
        key: K,
        bootstrap_arg: B,
    ) -> None:
        try:
            session = await self._build_session(key, bootstrap_arg)
        except Exception as exc:
            async with self._lock:
                if self._sessions.get(key) is future:
                    self._sessions.pop(key)
            future.set_exception(exc)
            raise
        future.set_result(session)

    async def _build_session(self, key: K, bootstrap_arg: B) -> ChatSession:
        boot = await self._bootstrap(key, bootstrap_arg)
        log.info(
            "chat_session_opened",
            key=key,
            db_chat_id=boot.db_chat_id,
            db_user_id=boot.db_user_id,
            is_admin=boot.is_admin,
        )
        return ChatSession(
            db_chat_id=boot.db_chat_id,
            db_user_id=boot.db_user_id,
            is_admin=boot.is_admin,
        )

    @abstractmethod
    async def _bootstrap(self, key: K, bootstrap_arg: B) -> SessionBootstrap:
        """Resolve surface key into DB user/chat ids."""

    @staticmethod
    async def _safe_resolve(future: asyncio.Future[ChatSession]) -> ChatSession | None:
        try:
            return await future
        except Exception as exc:
            log.warning("chat_session_resolve_failed", error=str(exc))
            return None

    @staticmethod
    async def _clear_persisted_thread(db_chat_id: int) -> None:
        async with SessionLocal() as db:
            await chat_service.set_codex_thread_id(db, db_chat_id, None)
            await db.commit()


def _failed_attempt(future: asyncio.Future[Any]) -> bool:
    """A done future with exception stays in the map only until next claim."""
    return future.done() and future.exception() is not None
