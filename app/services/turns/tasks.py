"""TaskIQ tasks для durable turn execution. Worker (`codex-worker`) запускає
`execute_turn(turn_id, ...)` після `kiq()`-enqueue з handler-а; at-least-once
redelivery + `finalize_once` CAS = exactly-once terminal.

A finished turn starts the next queued message and that message starts a
turn, so the task, the launcher and the drain are wired together here.
"""

import asyncio
import contextlib

import structlog
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from taskiq import TaskiqEvents

from app.config import settings
from app.db.base import SessionLocal
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.default import usage_limits
from app.services.codex_usage.poller import limit_hit
from app.services.message_queue.default import message_queue
from app.services.message_queue.drain import QueueDrain, SendOutcome
from app.services.turns.default import turn_service
from app.services.turns.launch import TurnLauncher
from app.services.turns.runner import execute_turn_inner
from app.services.users.default import user_service
from app.services.voice_calls.default import call_lock
from app.worker import broker, enqueue_broker


@broker.task
async def execute_turn(
    turn_id: int,
    text: str,
    image_urls: list[str],
    voice_reply: bool,
    client_id: str | None,
) -> None:
    await execute_turn_inner(
        turn_id,
        text=text,
        image_urls=tuple(image_urls),
        voice_reply=voice_reply,
        client_id=client_id,
    )
    await queue_drain.after_turn(turn_id)


turn_launcher = TurnLauncher(execute_turn, enqueue_broker.current, call_lock)
queue_drain = QueueDrain(
    message_queue, turn_launcher, turn_service, user_service, SessionLocal, usage_limits, limit_hit
)

log = structlog.get_logger(__name__)
_watch: dict[str, asyncio.Task[None] | None] = {"task": None}


async def _send_after_limits() -> None:
    """Lets held messages go once Codex's limit has reset."""
    while True:
        await asyncio.sleep(settings.CODEX_USAGE_LIMIT_CHECK_SECONDS)
        try:
            released = await usage_limits.released()
        except RedisError:
            log.exception("usage_limit_release_failed")
            continue
        # Let go first: a limit hit again meanwhile holds the chat anew inside
        # `send_next`. A send that could not go now is put back for the next look.
        for sidecar, chat_id in released:
            try:
                await usage_limits.let_go(sidecar, chat_id)
                outcome = await queue_drain.send_next(chat_id)
            except SQLAlchemyError, RedisError, OSError:
                log.exception("usage_limit_release_failed", chat_id=chat_id)
                outcome = SendOutcome.REFUSED
            if outcome is SendOutcome.REFUSED:
                await _hold_again(sidecar, chat_id)


async def _hold_again(sidecar: SidecarName, chat_id: int) -> None:
    try:
        await usage_limits.hold(sidecar, chat_id)
    except RedisError:
        log.exception("usage_limit_hold_again_failed", chat_id=chat_id)


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _start_limit_watch(_state: object) -> None:
    task = _watch["task"]
    if task is None or task.done():
        _watch["task"] = asyncio.create_task(_send_after_limits(), name="usage-limit-watch")


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _stop_limit_watch(_state: object) -> None:
    task = _watch["task"]
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        _watch["task"] = None
