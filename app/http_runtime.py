import asyncio
import faulthandler
import os
import signal
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from types import FrameType

from app.config import settings

TICKS_PER_STALL = 12
STALL_EXIT_CODE = 1
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)

type SignalHandler = Callable[[int, FrameType | None], object] | int | None

# Set by the stop signal and read by every worker's loop, so open streams end
# themselves and the server is not left waiting for them.
draining = threading.Event()


def drain_on_stop() -> None:
    """The server's own handler of a stop signal stays, called after the open
    streams are told to end: it waits for every connection to finish, and a
    stream finishes only when ended. Main thread only — signals reach no other."""
    for stop in STOP_SIGNALS:
        signal.signal(stop, partial(_stopping, signal.getsignal(stop)))


def _stopping(before: SignalHandler, signum: int, frame: FrameType | None) -> None:
    draining.set()
    if callable(before):
        before(signum, frame)


class LoopWatchdog:
    """Ends the process when a worker's event loop stops turning; Docker then
    starts the container again.

    The workers are threads of one process, each with a loop of its own, so a
    single process-wide timer cannot guard them: a healthy loop would keep
    pushing it back for a stalled one. Every loop stamps the time it last
    turned, and a thread of its own compares the stamps.
    """

    def __init__(self, stall_seconds: float) -> None:
        self._stall = stall_seconds
        self._tick = stall_seconds / TICKS_PER_STALL
        self._beats: dict[asyncio.AbstractEventLoop, float] = {}
        self._lock = threading.Lock()
        self._monitor: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._monitor is None:
                self._monitor = threading.Thread(
                    target=self._compare, name="loop-watchdog", daemon=True
                )
                self._monitor.start()

    def watch(self, loop: asyncio.AbstractEventLoop) -> None:
        self._beats[loop] = time.monotonic()
        loop.call_later(self._tick, self._beat, loop)

    def unwatch(self, loop: asyncio.AbstractEventLoop) -> None:
        self._beats.pop(loop, None)

    def stalled(self, now: float) -> bool:
        """A closed loop belongs to a worker that is gone, replaced or not: it
        will never turn again and is not a stall."""
        return any(
            now - beat > self._stall
            for loop, beat in list(self._beats.items())
            if not loop.is_closed()
        )

    def _beat(self, loop: asyncio.AbstractEventLoop) -> None:
        if loop in self._beats:
            self._beats[loop] = time.monotonic()
            loop.call_later(self._tick, self._beat, loop)

    def _compare(self) -> None:
        while not self.stalled(time.monotonic()):
            time.sleep(self._tick)
        faulthandler.dump_traceback(all_threads=True)
        os._exit(STALL_EXIT_CODE)


loop_watchdog = LoopWatchdog(settings.API_LOOP_STALL_SECONDS)


@asynccontextmanager
async def worker_lifecycle() -> AsyncIterator[None]:
    # A worker that is a process of its own (a Python built with the GIL) gets
    # the stop signal itself, on its main thread; a worker that is a thread
    # cannot take signals, and the server's process sets the flag for it.
    if threading.current_thread() is threading.main_thread():
        drain_on_stop()
    if not settings.API_LOOP_STALL_SECONDS:
        yield
        return
    loop = asyncio.get_running_loop()
    loop_watchdog.watch(loop)
    loop_watchdog.start()
    try:
        yield
    finally:
        loop_watchdog.unwatch(loop)
