import asyncio
import time

from app.http_runtime import TICKS_PER_STALL, LoopWatchdog

STALL_SECONDS = 0.6


async def test_turning_loop_is_not_stalled() -> None:
    watchdog = LoopWatchdog(STALL_SECONDS)
    loop = asyncio.get_running_loop()
    watchdog.watch(loop)
    try:
        await asyncio.sleep(STALL_SECONDS / TICKS_PER_STALL * 3)

        assert not watchdog.stalled(time.monotonic())
    finally:
        watchdog.unwatch(loop)


async def test_loop_that_missed_its_ticks_is_stalled() -> None:
    watchdog = LoopWatchdog(STALL_SECONDS)
    loop = asyncio.get_running_loop()
    watchdog.watch(loop)
    try:
        assert watchdog.stalled(time.monotonic() + STALL_SECONDS * 2)
    finally:
        watchdog.unwatch(loop)


async def test_one_stalled_loop_is_seen_beside_a_turning_one() -> None:
    watchdog = LoopWatchdog(STALL_SECONDS)
    turning = asyncio.get_running_loop()
    stopped = asyncio.new_event_loop()
    watchdog.watch(turning)
    watchdog.watch(stopped)
    try:
        await asyncio.sleep(STALL_SECONDS / TICKS_PER_STALL * 3)
        beat = time.monotonic()

        assert not watchdog.stalled(beat)
        watchdog.unwatch(turning)
        assert watchdog.stalled(beat + STALL_SECONDS * 2)
    finally:
        watchdog.unwatch(turning)
        watchdog.unwatch(stopped)
        stopped.close()


async def test_closed_loop_of_a_gone_worker_is_not_a_stall() -> None:
    watchdog = LoopWatchdog(STALL_SECONDS)
    gone = asyncio.new_event_loop()
    watchdog.watch(gone)
    gone.close()

    assert not watchdog.stalled(time.monotonic() + STALL_SECONDS * 2)


async def test_unwatched_loop_is_not_guarded() -> None:
    watchdog = LoopWatchdog(STALL_SECONDS)
    loop = asyncio.get_running_loop()
    watchdog.watch(loop)
    watchdog.unwatch(loop)

    assert not watchdog.stalled(time.monotonic() + STALL_SECONDS * 2)
