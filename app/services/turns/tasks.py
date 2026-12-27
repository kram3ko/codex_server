"""TaskIQ tasks для durable turn execution. Worker (`codex-worker`) запускає
`execute_turn(turn_id, ...)` після `kiq()`-enqueue з handler-а; at-least-once
redelivery + `finalize_once` CAS = exactly-once terminal.

A finished turn starts the next queued message and that message starts a
turn, so the task, the launcher and the drain are wired together here.
"""

from app.db.base import SessionLocal
from app.services.message_queue.default import message_queue
from app.services.message_queue.drain import QueueDrain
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


turn_launcher = TurnLauncher(execute_turn, enqueue_broker.current)
queue_drain = QueueDrain(
    message_queue, turn_launcher, turn_service, user_service, SessionLocal, call_lock
)
