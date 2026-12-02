import asyncio
import threading
from collections.abc import Callable


class LoopScoped[T]:
    """One instance per event loop.

    Each HTTP worker is a thread with a loop of its own, and a connection
    belongs to the loop that opened it — so whatever holds connections or
    tasks is built once per loop instead of once per process.
    """

    def __init__(self, build: Callable[[], T]) -> None:
        self._build = build
        self._instances: dict[asyncio.AbstractEventLoop, T] = {}
        self._lock = threading.Lock()

    def current(self) -> T:
        loop = asyncio.get_running_loop()
        instance = self._instances.get(loop)
        if instance is None:
            with self._lock:
                instance = self._instances.get(loop)
                if instance is None:
                    instance = self._build()
                    self._instances[loop] = instance
        return instance

    def discard(self) -> T | None:
        return self._instances.pop(asyncio.get_running_loop(), None)
