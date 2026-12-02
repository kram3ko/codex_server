from datetime import datetime

from sqlalchemy import BigInteger, DateTime, func
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import settings
from app.utils.loop_scoped import LoopScoped


class Base(DeclarativeBase):
    """ORM base. Кожна таблиця наслідує id + created_at + updated_at.

    Append-only таблиці (messages, events) теж дістають updated_at — він
    просто не апдейтиться, бо рядки не змінюються. Простіше, ніж
    селективно вмикати.
    """

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


def _build_engine() -> AsyncEngine:
    return create_async_engine(
        settings.DATABASE_URL,
        echo=settings.DB_ECHO,
        pool_pre_ping=True,
    )


class LoopScopedSessions:
    """Session factory whose connection pool belongs to the calling event loop."""

    def __init__(self) -> None:
        self._engines = LoopScoped(_build_engine)

    def __call__(self) -> AsyncSession:
        return AsyncSession(self._engines.current(), expire_on_commit=False)

    async def dispose(self) -> None:
        engine = self._engines.discard()
        if engine is not None:
            await engine.dispose()


SessionLocal = LoopScopedSessions()
