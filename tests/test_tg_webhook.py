from typing import Any

import httpx2
import pytest
from aiogram import Bot, Dispatcher
from aiogram.dispatcher.event.bases import UNHANDLED
from fastapi import FastAPI

from app.api import tg_webhook
from app.utils.loop_scoped import LoopScoped

SECRET = "webhook-secret"
SECRET_HEADER = {"X-Telegram-Bot-Api-Secret-Token": SECRET}


class _BotService:
    webhook_secret = SECRET

    def __init__(self) -> None:
        self.fed: list[dict[str, Any]] = []

    async def feed_update(self, update: dict[str, Any]) -> None:
        self.fed.append(update)


@pytest.fixture
def bot_service(monkeypatch: pytest.MonkeyPatch) -> _BotService:
    service = _BotService()
    monkeypatch.setattr(tg_webhook, "tg_bot_service", LoopScoped(lambda: service))
    return service


@pytest.fixture
async def client() -> httpx2.AsyncClient:
    app = FastAPI()
    app.include_router(tg_webhook.router)
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test")


async def test_update_reaches_the_bot_as_it_arrived(
    client: httpx2.AsyncClient, bot_service: _BotService
) -> None:
    response = await client.post("/tg/webhook", json={"update_id": 7}, headers=SECRET_HEADER)

    assert response.status_code == 200
    assert bot_service.fed == [{"update_id": 7}]


async def test_wrong_secret_is_refused(
    client: httpx2.AsyncClient, bot_service: _BotService
) -> None:
    response = await client.post(
        "/tg/webhook", json={"update_id": 7}, headers={"X-Telegram-Bot-Api-Secret-Token": "other"}
    )

    assert response.status_code == 403
    assert bot_service.fed == []


async def test_body_that_is_not_json_is_refused(
    client: httpx2.AsyncClient, bot_service: _BotService
) -> None:
    response = await client.post("/tg/webhook", content=b"not json", headers=SECRET_HEADER)

    assert response.status_code == 400
    assert bot_service.fed == []


async def test_update_the_dispatcher_cannot_validate_is_skipped_not_raised() -> None:
    bot = Bot("123456:" + "a" * 35)
    try:
        result = await Dispatcher().feed_raw_update(bot, {"update_id": 7, "message": "garbage"})
    finally:
        await bot.session.close()

    assert result is UNHANDLED
