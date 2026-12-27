"""Process-wide AuthService singleton bound to settings."""

from datetime import timedelta

from app.config import settings
from app.services.auth.service import AuthService
from app.services.auth.telegram_web_app import TelegramWebAppAuth

auth_service = AuthService(settings)

# The bot's token is loaded from the integrations at runtime, so it is read on each sign-in.
telegram_web_app_auth = TelegramWebAppAuth(
    lambda: settings.TG_BOT_TOKEN, timedelta(seconds=settings.TG_WEB_APP_MAX_AGE_SECONDS)
)
