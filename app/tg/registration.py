"""Telling Telegram where to deliver updates."""

import asyncio

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter

WEBHOOK_ATTEMPTS = 3


async def register_webhook(bot: Bot, url: str, secret: str, allowed_updates: list[str]) -> None:
    """Every worker registers the same webhook at startup, and Telegram turns
    away all but the first for a second or so. The wait it names is honoured:
    a worker that gave up would drop the updates routed to it."""
    for attempt in range(1, WEBHOOK_ATTEMPTS + 1):
        try:
            await bot.set_webhook(
                url=url,
                secret_token=secret,
                allowed_updates=allowed_updates,
                drop_pending_updates=False,
            )
        except TelegramRetryAfter as busy:
            if attempt == WEBHOOK_ATTEMPTS:
                raise
            await asyncio.sleep(busy.retry_after)
        else:
            return
