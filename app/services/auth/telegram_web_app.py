"""Signing in from the Telegram Mini App with the launch data Telegram signs."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from aiogram.utils.web_app import safe_parse_webapp_init_data


class InvalidLaunchData(Exception):
    pass


class TelegramWebAppAuth:
    def __init__(self, bot_token: Callable[[], str], max_age: timedelta) -> None:
        self._bot_token = bot_token
        self._max_age = max_age

    def user_id(self, init_data: str, now: datetime | None = None) -> int:
        """The Telegram id the launch data was signed for by this bot, if recent."""
        token = self._bot_token()
        if not token:
            raise InvalidLaunchData("the Telegram bot is not configured")
        try:
            data = safe_parse_webapp_init_data(token, init_data)
        except ValueError as exc:
            raise InvalidLaunchData("the launch data is not signed by this bot") from exc
        if data.user is None:
            raise InvalidLaunchData("the launch data names no user")
        if (now or datetime.now(UTC)) - data.auth_date > self._max_age:
            raise InvalidLaunchData("the launch data has expired; reopen the app")
        return data.user.id
