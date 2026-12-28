"""`Listener`: a signal's payload, skipping anything else, or nothing after the wait."""

from unittest.mock import create_autospec

from redis.asyncio.client import PubSub

from app.services.signals import Listener


async def test_the_payload_of_the_next_signal_comes_back() -> None:
    pubsub = create_autospec(PubSub, instance=True)
    pubsub.get_message.side_effect = [None, {"type": "pong"}, {"type": "message", "data": "admin"}]

    assert await Listener(pubsub).next(None) == "admin"


async def test_nothing_comes_back_once_the_wait_is_over() -> None:
    pubsub = create_autospec(PubSub, instance=True)
    pubsub.get_message.return_value = None

    assert await Listener(pubsub).next(0) is None
    assert pubsub.get_message.await_args is not None
    assert pubsub.get_message.await_args.kwargs["timeout"] == 0
