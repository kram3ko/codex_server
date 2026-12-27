from unittest.mock import create_autospec

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SetWebhook

from app.tg.registration import WEBHOOK_ATTEMPTS, register_webhook

URL = "https://example.test/tg/webhook"


def _busy() -> TelegramRetryAfter:
    return TelegramRetryAfter(
        method=SetWebhook(url=URL), message="Too Many Requests", retry_after=0
    )


async def test_a_webhook_turned_away_for_a_moment_is_registered_after_the_wait() -> None:
    bot = create_autospec(Bot, instance=True)
    bot.set_webhook.side_effect = [_busy(), True]

    await register_webhook(bot, URL, "secret", ["message"])

    assert bot.set_webhook.await_count == 2
    bot.set_webhook.assert_awaited_with(
        url=URL, secret_token="secret", allowed_updates=["message"], drop_pending_updates=False
    )


async def test_a_webhook_turned_away_every_time_is_a_failure() -> None:
    bot = create_autospec(Bot, instance=True)
    bot.set_webhook.side_effect = [_busy() for _ in range(WEBHOOK_ATTEMPTS)]

    with pytest.raises(TelegramRetryAfter):
        await register_webhook(bot, URL, "secret", ["message"])

    assert bot.set_webhook.await_count == WEBHOOK_ATTEMPTS
