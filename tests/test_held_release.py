"""`HeldRelease`: held chats go once Codex can take them, and wait otherwise."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import create_autospec

import pytest

from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.limit import UsageLimits
from app.services.message_queue.drain import QueueDrain, SendOutcome
from app.services.message_queue.release import HeldRelease

RETRY = timedelta(minutes=1)


class _Parts:
    def __init__(self, released: list[tuple[SidecarName, int]]) -> None:
        self.limits = create_autospec(UsageLimits, instance=True)
        self.limits.released.return_value = released
        self.drain = create_autospec(QueueDrain, instance=True)
        self.limits.next_retry.return_value = None
        self.release = HeldRelease(self.limits, self.drain, RETRY)


@pytest.mark.parametrize("outcome", [SendOutcome.STARTED, SendOutcome.EMPTY, SendOutcome.HELD])
async def test_a_chat_that_went_or_was_held_anew_is_not_held_again(outcome: SendOutcome) -> None:
    parts = _Parts([(SidecarName.GUEST, 7)])
    parts.drain.send_next.return_value = outcome

    await parts.release.release_due()

    parts.limits.let_go.assert_awaited_once_with(SidecarName.GUEST, 7)
    parts.drain.send_next.assert_awaited_once_with(7)
    parts.limits.hold.assert_not_awaited()


async def test_a_chat_that_cannot_send_now_is_tried_again_later() -> None:
    parts = _Parts([(SidecarName.ADMIN, 7), (SidecarName.GUEST, 8)])
    parts.drain.send_next.side_effect = [SendOutcome.REFUSED, SendOutcome.STARTED]

    await parts.release.release_due()

    parts.limits.hold.assert_awaited_once()
    call = parts.limits.hold.await_args
    assert call is not None and call.args == (SidecarName.ADMIN, 7)
    retry_in = call.kwargs["not_before"] - datetime.now(UTC)
    assert timedelta(seconds=50) < retry_in <= RETRY


async def test_a_chat_whose_send_broke_is_held_again() -> None:
    parts = _Parts([(SidecarName.ADMIN, 7)])
    parts.drain.send_next.side_effect = OSError("database is gone")

    await parts.release.release_due()

    parts.limits.hold.assert_awaited_once()


async def test_the_worker_wakes_at_the_soonest_reset_or_retry_or_on_a_change() -> None:
    parts = _Parts([])
    listener = parts.limits.listen.return_value.__aenter__.return_value
    reset = datetime.now(UTC) + timedelta(minutes=10)
    parts.limits.next_reset.side_effect = [reset, None]
    parts.limits.next_retry.side_effect = [reset + timedelta(minutes=1), None]
    listener.next.side_effect = ["guest", asyncio.CancelledError]

    with pytest.raises(asyncio.CancelledError):
        await parts.release.run()

    waits = [call.args[0] for call in listener.next.await_args_list]
    assert 0 < waits[0] <= 600
    assert waits[1] is None
    assert parts.limits.released.await_count == 2
