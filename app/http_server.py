import asyncio
import signal

import uvloop
from granian import Granian, loops
from granian.constants import HTTPModes, Interfaces, Loops

from app.config import settings
from app.http_runtime import drain_on_stop

TARGET = "app.main:app"
HOST = "0.0.0.0"
PORT = 8000
BACKLOG = 2048

# Granian gives its loggers handlers of their own that do not propagate; routed
# to the root instead, its lines come out in the application's format.
SERVER_LOGGERS = {
    "loggers": {
        "_granian": {"handlers": [], "propagate": True},
        "granian.access": {"handlers": [], "propagate": True},
    }
}


class WorkerLoop(uvloop.Loop):
    """Granian closes a worker's loop as it stands; whatever a library left
    running on it is ended first, the way `asyncio.run` ends its loop, instead
    of being destroyed mid-await."""

    def close(self) -> None:
        if not self.is_closed():
            leftover = asyncio.all_tasks(self)
            for task in leftover:
                task.cancel()
            if leftover:
                self.run_until_complete(asyncio.gather(*leftover, return_exceptions=True))
            self.run_until_complete(self.shutdown_asyncgens())
        super().close()


@loops.register(Loops.auto)
def build_worker_loop() -> asyncio.AbstractEventLoop:
    loop = WorkerLoop()
    asyncio.set_event_loop(loop)
    return loop


def serve() -> None:
    """On free-threaded Python the workers are threads of this one process,
    each with its own event loop, and a thread cannot be killed — so there is
    no kill timeout here: the container's stop grace period is the limit."""
    server = Granian(
        TARGET,
        address=HOST,
        port=PORT,
        interface=Interfaces.ASGI,
        workers=settings.API_WORKERS,
        loop=Loops.auto,
        http=HTTPModes.auto,
        backlog=BACKLOG,
        respawn_failed_workers=True,
        log_dictconfig=SERVER_LOGGERS,
    )
    server.on_startup(_take_over_signals)
    server.serve()


def _take_over_signals() -> None:
    """Signals reach the main thread only, which is where Granian runs its
    startup hooks. Its reload on SIGHUP swaps workers one by one and waits for
    the old one without a limit, so an open stream would hold it forever:
    reloading is a container restart here, and the signal is ignored."""
    drain_on_stop()
    signal.signal(signal.SIGHUP, signal.SIG_IGN)


if __name__ == "__main__":
    serve()
