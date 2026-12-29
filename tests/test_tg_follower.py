"""`send_outcome`: a turn's outcome sent through Telegram's flood limits and outages."""

from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage

from app.tg.delivery import follower
from app.tg.delivery.follower import Shown, send_outcome

_METHOD = SendMessage(chat_id=1, text="reply")


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(follower.asyncio, "sleep", sleep)
    return sleep


async def test_a_flood_wait_is_waited_out_and_the_outcome_sent(slept):
    send = AsyncMock(side_effect=[TelegramRetryAfter(_METHOD, "flood", retry_after=7), None])

    assert await send_outcome(1, send) is Shown.SETTLED
    assert send.await_count == 2
    slept.assert_awaited_once_with(7)


async def test_an_outage_that_lasts_leaves_the_turn_undelivered(slept):
    send = AsyncMock(side_effect=TelegramNetworkError(_METHOD, "down"))

    assert await send_outcome(1, send) is Shown.UNSENT
    assert send.await_count == 4


async def test_a_chat_that_refuses_for_good_is_given_up(slept):
    send = AsyncMock(side_effect=TelegramForbiddenError(_METHOD, "bot was blocked"))

    assert await send_outcome(1, send) is Shown.SETTLED
    assert send.await_count == 1
    slept.assert_not_called()


async def test_a_turn_without_an_outcome_yet_is_left_for_later(slept):
    assert await send_outcome(1, AsyncMock(return_value=False)) is Shown.CUT_SHORT
