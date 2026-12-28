"""Codex plan usage via app-server rate-limit RPC/notifications.

Fetched on-demand from the sidecar — no filesystem coupling.
"""

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.services.codex.client import CodexClient
from app.services.codex.shared import Method


class UsageWindow(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    used_percent: float = Field(description="Скільки квоти вже витрачено у цьому вікні (0-100).")
    window_minutes: int = Field(description="Тривалість rate-limit вікна у хвилинах.")
    resets_at: datetime | None = Field(
        default=None, description="Коли вікно ресетне; None якщо невідомо."
    )

    @property
    def left_percent(self) -> float:
        return max(0.0, 100.0 - self.used_percent)


class CodexUsage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    updated_at: datetime | None = Field(
        default=None, description="Коли snapshot прийшов від sidecar."
    )
    plan_type: str | None = Field(
        default=None, description="`plan_type` з `account/rateLimits/read` (напр. `pro`)."
    )
    primary: UsageWindow | None = Field(
        default=None, description="Основне rate-limit вікно (зазвичай 5 hours)."
    )
    secondary: UsageWindow | None = Field(default=None, description="Додаткове вікно (weekly).")
    limited_until: datetime | None = Field(
        default=None, description="Until when Codex refuses work because the limit is spent."
    )
    reset_credits: int = Field(
        default=0, description="Credits the account has earned to reset a spent limit early."
    )


class ResetOutcome(StrEnum):
    RESET = "reset"
    NOTHING_TO_RESET = "nothingToReset"
    NO_CREDIT = "noCredit"
    ALREADY_REDEEMED = "alreadyRedeemed"

    @property
    def lifts_limit(self) -> bool:
        return self in (ResetOutcome.RESET, ResetOutcome.ALREADY_REDEEMED)


class RateLimitWindowIn(BaseModel):
    """Inbound rate-limit window from the sidecar."""

    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)

    used_percent: float | None = None
    window_duration_mins: int | None = None
    resets_at: float | None = None


class RateLimitSnapshot(BaseModel):
    """Boundary DTO for the `account/rateLimits/read` reply."""

    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)

    plan_type: str | None = None
    primary: RateLimitWindowIn | None = None
    secondary: RateLimitWindowIn | None = None


class ResetCreditsIn(BaseModel):
    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)

    available_count: int = 0


class RateLimitsAnswer(BaseModel):
    """Boundary DTO for the whole `account/rateLimits/read` answer."""

    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)

    rate_limits: RateLimitSnapshot | None = None
    rate_limit_reset_credits: ResetCreditsIn | None = None


class ResetAnswer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    outcome: ResetOutcome


class CodexUsageService:
    async def latest(self, client: CodexClient) -> CodexUsage | None:
        answer = RateLimitsAnswer.model_validate(
            await client.call(Method.ACCOUNT_RATE_LIMITS_READ, {})
        )
        if answer.rate_limits is None:
            return None
        credits = answer.rate_limit_reset_credits
        return parse_usage(answer.rate_limits).model_copy(
            update={"reset_credits": credits.available_count if credits is not None else 0}
        )

    async def use_reset_credit(self, client: CodexClient) -> ResetOutcome:
        # One attempt, one key: Codex then never spends two credits on it.
        answer = await client.call(
            Method.ACCOUNT_RATE_LIMIT_RESET_CREDIT_CONSUME, {"idempotencyKey": str(uuid.uuid4())}
        )
        return ResetAnswer.model_validate(answer).outcome

    def from_rate_limits(self, snapshot: dict[str, Any]) -> CodexUsage:
        return parse_usage(RateLimitSnapshot.model_validate(snapshot))


def parse_usage(snapshot: RateLimitSnapshot) -> CodexUsage:
    return CodexUsage(
        updated_at=datetime.now(UTC),
        plan_type=snapshot.plan_type,
        primary=_to_window(snapshot.primary),
        secondary=_to_window(snapshot.secondary),
    )


def _to_window(window: RateLimitWindowIn | None) -> UsageWindow | None:
    if window is None or window.used_percent is None:
        return None
    resets_at = (
        datetime.fromtimestamp(window.resets_at, UTC) if window.resets_at is not None else None
    )
    return UsageWindow(
        used_percent=window.used_percent,
        window_minutes=window.window_duration_mins or 0,
        resets_at=resets_at,
    )
