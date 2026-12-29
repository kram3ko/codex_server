"""How far a turn's outcome has got into its Telegram chat."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TgDelivery(Base):
    __tablename__ = "tg_deliveries"

    turn_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("turns.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    # Set once the outcome is in the chat, or Telegram refused it for good.
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Showings that ended with Telegram out of reach.
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Messages of the outcome already sent; a retry sends only the rest.
    parts_sent: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # How much of the reply the streamed message shows; None until it is final.
    shown_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
