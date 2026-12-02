import asyncio

from app.http_server import WorkerLoop


def test_closing_the_loop_ends_tasks_left_running_on_it() -> None:
    loop = WorkerLoop()
    ended = False

    async def left_running() -> None:
        nonlocal ended
        try:
            await asyncio.Event().wait()
        finally:
            ended = True

    task = loop.create_task(left_running())
    loop.run_until_complete(asyncio.sleep(0))

    loop.close()

    assert ended
    assert task.cancelled()


def test_closing_twice_is_harmless() -> None:
    loop = WorkerLoop()
    loop.close()

    loop.close()

    assert loop.is_closed()
