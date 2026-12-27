"""Application user — link point between TG, web and any future surface."""

from sqlalchemy import BigInteger, Boolean, Enum, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import ENUM_NAMES, UserRole


class User(Base):
    __tablename__ = "users"

    tg_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        unique=True,
        nullable=True,
        index=True,
    )
    email: Mapped[str | None] = mapped_column(
        String(255),
        unique=True,
        nullable=True,
        index=True,
    )
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tg_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name=ENUM_NAMES[UserRole]),
        nullable=False,
        default=UserRole.USER,
        server_default=UserRole.USER.value,
    )
    # Administrators may always call; everyone else only once granted.
    voice_calls: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # The account's voice is shared, so each caller's choice is applied as their call starts.
    call_voice: Mapped[str | None] = mapped_column(String(64), nullable=True)

    @property
    def can_call(self) -> bool:
        return self.role is UserRole.ADMIN or self.voice_calls
