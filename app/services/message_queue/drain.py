from collections.abc import Callable

import structlog
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TurnStatus
from app.services import rate_limit
from app.services.message_queue.service import MessageQueueService
from app.services.turns.attachments import UploadMissing
from app.services.turns.launch import EnqueueFailed, TurnLauncher
from app.services.turns.service import TurnService
from app.services.users.service import UserService
from app.services.voice_calls.lock import CallLock

log = structlog.get_logger(__name__)


class QueueDrain:
    """Turns the oldest queued message of a chat into its next turn."""

    def __init__(
        self,
        queue: MessageQueueService,
        launcher: TurnLauncher,
        turns: TurnService,
        users: UserService,
        sessions: Callable[[], AsyncSession],
        calls: CallLock,
    ) -> None:
        self._queue = queue
        self._calls = calls
        self._launcher = launcher
        self._turns = turns
        self._users = users
        self._sessions = sessions

    async def after_turn(self, turn_id: int) -> None:
        """A reply that ended on its own lets the next message go.

        After a stop or a failure the queue waits for the user instead of
        firing into the same trouble.
        """
        try:
            async with self._sessions() as db:
                turn = await self._turns.get_by_id(db, turn_id)
            if turn is not None and turn.status is TurnStatus.COMPLETED:
                await self.send_next(turn.chat_id)
        except SQLAlchemyError, RedisError, OSError:
            log.exception("message_queue_drain_failed", turn_id=turn_id)

    async def send_next(self, chat_id: int) -> bool:
        """False when no turn was started: nothing queued, the chat is busy,
        or the user is over their limit. The message then stays queued."""
        if await self._calls.held(chat_id):
            return False
        async with self._sessions() as db:
            if await self._turns.get_active_for_chat(db, chat_id) is not None:
                return False
            queued = await self._queue.take_next(db, chat_id)
            if queued is None:
                return False
            user = await self._users.get(db, queued.user_id)
            if user is None:
                return False
            try:
                await rate_limit.reserve_turn(user)
            except rate_limit.RateLimited:
                log.info("message_queue_rate_limited", chat_id=chat_id)
                return False

            bound_turn_id: int | None = None
            handed_over = False
            try:
                prepared = await self._launcher.prepare(
                    chat_id=chat_id,
                    user=user,
                    text=queued.text,
                    upload_ids=list(queued.upload_ids),
                    client_id=None,
                )
                turn = await self._launcher.create(db, prepared)
                if turn is None:
                    return False
                await db.commit()
                await rate_limit.bind_turn(user, turn.id)
                bound_turn_id = turn.id
                await self._launcher.enqueue(turn.id, prepared)
                handed_over = True
                return True
            except UploadMissing as exc:
                # Its file is gone, so it can never be sent and would block the rest.
                log.warning("message_queue_upload_missing", chat_id=chat_id, upload=exc.upload_id)
                await db.commit()
                return False
            except EnqueueFailed:
                return False
            finally:
                if not handed_over:
                    if bound_turn_id is None:
                        await rate_limit.release_turn(user)
                    else:
                        await rate_limit.release_bound_turn(bound_turn_id)
