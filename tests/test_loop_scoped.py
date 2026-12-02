import asyncio

from app.utils.loop_scoped import LoopScoped


async def test_one_loop_keeps_one_instance() -> None:
    scoped = LoopScoped(object)

    assert scoped.current() is scoped.current()


def test_each_loop_gets_its_own_instance() -> None:
    scoped = LoopScoped(object)

    async def current() -> object:
        return scoped.current()

    assert asyncio.run(current()) is not asyncio.run(current())


async def test_discard_hands_back_the_instance_and_forgets_it() -> None:
    scoped = LoopScoped(object)
    first = scoped.current()

    assert scoped.discard() is first
    assert scoped.discard() is None
    assert scoped.current() is not first
