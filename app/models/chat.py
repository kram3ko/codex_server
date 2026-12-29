"""Chat = persistent conversation thread (web or TG) for one user.

Codex thread state живе тільки в RAM на стороні sidecar — ми його НЕ
персистимо, бо persistence давала б ілюзію rehydration що ламається на
кожен рестарт sidecar. Якщо потрібно справжнє відновлення контексту —
replay messages-таблиці в новий thread (TODO).
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import ChatSource

TITLE_MAX_LENGTH = 255


class Chat(Base):
    __tablename__ = "chats"
    # Partial: тільки TELEGRAM. WEB-рядки мають NULL у обох колонках і їх може бути
    # багато на юзера. NULLS NOT DISTINCT — щоб личка (thread_id IS NULL) не дублилась.
    __table_args__ = (
        Index(
            "uq_chats_tg_chat_thread",
            "tg_chat_id",
            "tg_message_thread_id",
            unique=True,
            postgresql_where=text("source = 'TELEGRAM'"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[ChatSource] = mapped_column(
        Enum(ChatSource, name="chat_source"),
        nullable=False,
    )
    tg_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tg_message_thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Codex CLI sidecar тримає thread state in-memory. Зберігаємо id для
    # token-економії поки sidecar живе; на restart валідація йде через
    # optimistic retry: -32600 thread not found → invalidate + open new.
    codex_thread_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(String(TITLE_MAX_LENGTH), nullable=True)
    last_msg_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    pinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A folder under CODEX_PROJECTS_DIR; none means Codex Server itself.
    project: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # More folders under CODEX_PROJECTS_DIR the chat works with besides `project`.
    related_projects: Mapped[list[str]] = mapped_column(
        ARRAY(String(255)), nullable=False, default=list, server_default="{}"
    )
    # Set when the projects change under a running thread; the next turn tells
    # Codex and clears it, so a change is never lost or applied out of order.
    projects_changed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # A fresh context (`/new`) starts after this message: a new thread is filled
    # only with what came later. None means from the chat's first message.
    history_after_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
