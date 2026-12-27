from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models import User, UserRole
from app.models.runtime_setting import (
    ASYNC_COMPACT_PERCENT_DEFAULT,
    COMPACT_PERCENT_MAX,
    TG_BOT_API_DOWNLOAD_LIMIT_MB,
    RuntimeSetting,
)

MB = 1024 * 1024


class UserKind(StrEnum):
    ADMIN = "admin"
    WEB_USER = "web_user"
    TG_GUEST = "tg_guest"


def user_kind(user: User) -> UserKind:
    if user.role == UserRole.ADMIN:
        return UserKind.ADMIN
    if user.email:
        return UserKind.WEB_USER
    return UserKind.TG_GUEST


class TurnLimits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    active: int = Field(ge=0, description="Одночасних turn-ів на юзера; 0 — без ліміту.")
    hourly: int = Field(ge=0, description="Turn-ів за ковзну годину; 0 — без ліміту.")


UNLIMITED = TurnLimits(active=0, hourly=0)


class Compaction(BaseModel):
    """When Codex shortens a thread's history by itself."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    token_limit: int = Field(
        default=0, ge=0, description="Context tokens that trigger compaction; 0 — Codex default."
    )
    after_reply_percent: int = Field(
        default=0,
        ge=0,
        le=COMPACT_PERCENT_MAX,
        description="Compact after a reply once this share of the context is used; 0 — off.",
    )
    background: bool = Field(
        default=False, description="Compact in the background while the turn goes on."
    )
    background_percent: int = Field(
        default=ASYNC_COMPACT_PERCENT_DEFAULT,
        ge=1,
        le=COMPACT_PERCENT_MAX,
        description="Share of the context that starts background compaction.",
    )

    def thread_config(self) -> dict[str, Any]:
        """Dotted keys, deep-merged by Codex over its config.toml."""
        config: dict[str, Any] = {
            "features.async_compaction": {
                "enabled": self.background,
                "model_async_compact_threshold_percent": self.background_percent,
            },
            "model_post_turn_compact_threshold_percent": self.after_reply_percent,
        }
        if self.token_limit:
            config["model_auto_compact_token_limit"] = self.token_limit
        return config


class RuntimeSettings(BaseModel):
    """Boundary DTO адмін-API ↔ строка `runtime_settings`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    web_user: TurnLimits = TurnLimits(active=2, hourly=0)
    tg_guest: TurnLimits = TurnLimits(active=3, hourly=0)
    tg_guest_max_upload_mb: int = Field(
        default=TG_BOT_API_DOWNLOAD_LIMIT_MB,
        ge=0,
        le=TG_BOT_API_DOWNLOAD_LIMIT_MB,
        description="Макс. розмір вкладення TG-гостя у MB; 0 — без ліміту (стеля Bot API 20).",
    )
    compaction: Compaction = Compaction()

    @classmethod
    def from_row(cls, row: RuntimeSetting) -> RuntimeSettings:
        return cls(
            web_user=TurnLimits(active=row.web_user_active, hourly=row.web_user_hourly),
            tg_guest=TurnLimits(active=row.tg_guest_active, hourly=row.tg_guest_hourly),
            tg_guest_max_upload_mb=row.tg_guest_max_upload_mb,
            compaction=Compaction(
                token_limit=row.auto_compact_token_limit,
                after_reply_percent=row.post_turn_compact_percent,
                background=row.async_compact_enabled,
                background_percent=row.async_compact_percent,
            ),
        )

    def apply_to(self, row: RuntimeSetting) -> None:
        row.web_user_active = self.web_user.active
        row.web_user_hourly = self.web_user.hourly
        row.tg_guest_active = self.tg_guest.active
        row.tg_guest_hourly = self.tg_guest.hourly
        row.tg_guest_max_upload_mb = self.tg_guest_max_upload_mb
        row.auto_compact_token_limit = self.compaction.token_limit
        row.post_turn_compact_percent = self.compaction.after_reply_percent
        row.async_compact_enabled = self.compaction.background
        row.async_compact_percent = self.compaction.background_percent

    def turn_limits(self, kind: UserKind) -> TurnLimits:
        match kind:
            case UserKind.ADMIN:
                return UNLIMITED
            case UserKind.WEB_USER:
                return self.web_user
            case UserKind.TG_GUEST:
                return self.tg_guest

    def max_upload_bytes(self, kind: UserKind) -> int | None:
        if kind is not UserKind.TG_GUEST or self.tg_guest_max_upload_mb == 0:
            return None
        return self.tg_guest_max_upload_mb * MB
