"""`send_outcome` and `Parts`: an outcome sent through flood limits and outages,
with what already went out never sent again."""

from unittest.mock import AsyncMock, create_autospec

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError, TelegramRetryAfter
from aiogram.methods import SendMessage

from app.tg.delivery import outcome
from app.tg.delivery.ledger import DeliveryLedger, DeliveryState
from app.tg.delivery.outcome import Parts, Shown, send_outcome

_METHOD = SendMessage(chat_id=1, text="reply")


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    sleep = AsyncMock()
    monkeypatch.setattr(outcome.asyncio, "sleep", sleep)
    return sleep


def _ledger(parts_sent: int = 0) -> DeliveryLedger:
    ledger = create_autospec(DeliveryLedger, instance=True)
    sent = {"parts": parts_sent}

    async def state(_turn_id: int) -> DeliveryState:
        return DeliveryState(parts_sent=sent["parts"], shown_chars=None)

    async def sent_parts(_turn_id: int, parts: int) -> None:
        sent["parts"] = parts

    ledger.state.side_effect = state
    ledger.sent_parts.side_effect = sent_parts
    return ledger


def _sending(*steps: AsyncMock):
    async def send(parts: Parts) -> bool:
        for step in steps:
            await parts.send(step)
        return True

    return send


async def test_a_flood_wait_is_waited_out_and_the_outcome_sent(slept):
    part = AsyncMock(side_effect=[TelegramRetryAfter(_METHOD, "flood", retry_after=7), None])

    assert await send_outcome(_ledger(), 1, _sending(part)) is Shown.SETTLED
    assert part.await_count == 2
    slept.assert_awaited_once_with(7)


async def test_an_outage_that_lasts_leaves_the_turn_undelivered(slept):
    part = AsyncMock(side_effect=TelegramNetworkError(_METHOD, "down"))

    assert await send_outcome(_ledger(), 1, _sending(part)) is Shown.UNSENT
    assert part.await_count == 4


async def test_a_chat_that_refuses_for_good_is_given_up(slept):
    part = AsyncMock(side_effect=TelegramForbiddenError(_METHOD, "bot was blocked"))

    assert await send_outcome(_ledger(), 1, _sending(part)) is Shown.SETTLED
    assert part.await_count == 1
    slept.assert_not_called()


async def test_a_turn_without_an_outcome_yet_is_left_for_later(slept):
    assert await send_outcome(_ledger(), 1, AsyncMock(return_value=False)) is Shown.CUT_SHORT


async def test_a_retry_sends_only_the_parts_that_did_not_go_out(slept):
    first = AsyncMock()
    second = AsyncMock(side_effect=[TelegramNetworkError(_METHOD, "down"), None])
    third = AsyncMock()

    shown = await send_outcome(_ledger(), 1, _sending(first, second, third))

    assert shown is Shown.SETTLED
    assert first.await_count == 1
    assert second.await_count == 2
    assert third.await_count == 1


async def test_parts_sent_before_a_restart_are_not_sent_again(slept):
    first, second = AsyncMock(), AsyncMock()

    assert await send_outcome(_ledger(parts_sent=1), 1, _sending(first, second)) is Shown.SETTLED
    first.assert_not_awaited()
    second.assert_awaited_once()
