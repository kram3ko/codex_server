from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import StrEnum

import structlog
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import QueuedMessage, TurnStatus, UserRole
from app.services import rate_limit
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.limit import UsageLimits
from app.services.message_queue.service import MessageQueueService
from app.services.turns.attachments import UploadMissing
from app.services.turns.launch import ChatInCall, EnqueueFailed, TurnContext, TurnLauncher
from app.services.turns.service import TurnService
from app.services.users.service import UserService

log = structlog.get_logger(__name__)


class SendOutcome(StrEnum):
    STARTED = "started"
    # Nothing left that could ever go.
    EMPTY = "empty"
    # Codex's limit is spent or nobody is signed in; the chat waits for that to end.
    HELD = "held"
    # Not now: the chat is busy or in a call, or the user is over their limit.
    REFUSED = "refused"


class QueueDrain:
    """Turns the oldest queued message of a chat into its next turn."""

    def __init__(
        self,
        queue: MessageQueueService,
        launcher: TurnLauncher,
        turns: TurnService,
        users: UserService,
        sessions: Callable[[], AsyncSession],
        limits: UsageLimits,
        limit_hit: Callable[[SidecarName], Awaitable[datetime]],
    ) -> None:
        self._queue = queue
        self._launcher = launcher
        self._turns = turns
        self._users = users
        self._sessions = sessions
        self._limits = limits
        self._limit_hit = limit_hit

    async def after_turn(self, turn_id: int) -> None:
        """A reply that ended on its own lets the next message go.

        After a stop or a failure the queue waits for the user instead of
        firing into the same trouble; a spent Codex limit holds it until
        the limit resets.
        """
        try:
            async with self._sessions() as db:
                turn = await self._turns.get_by_id(db, turn_id)
            if turn is None:
                return
            if turn.status is TurnStatus.COMPLETED:
                await self.send_next(turn.chat_id)
            elif turn.error_code == CodexErrorCode.USAGE_LIMIT:
                sidecar = SidecarName.normalize(turn.sidecar)
                await self._limit_hit(sidecar)
                await self._limits.hold(sidecar, turn.chat_id)
        except SQLAlchemyError, RedisError, OSError:
            log.exception("message_queue_drain_failed", turn_id=turn_id)

    async def send_next(self, chat_id: int) -> SendOutcome:
        """Unless a turn started, the message stays queued."""
        async with self._sessions() as db:
            if await self._turns.get_active_for_chat(db, chat_id) is not None:
                return SendOutcome.REFUSED
            queued = await self._queue.take_next(db, chat_id)
            if queued is None:
                return SendOutcome.EMPTY
            user = await self._users.get(db, queued.user_id)
            if user is None:
                return SendOutcome.EMPTY
            sidecar = SidecarName.for_admin(user.role == UserRole.ADMIN)
            if await self._limits.held_back(sidecar):
                await self._limits.hold(sidecar, chat_id)
                return SendOutcome.HELD
            try:
                await rate_limit.reserve_turn(user)
            except rate_limit.RateLimited:
                log.info("message_queue_rate_limited", chat_id=chat_id)
                return SendOutcome.REFUSED

            bound_turn_id: int | None = None
            handed_over = False
            try:
                context = TurnContext.from_meta(queued.meta)
                prepared = await self._launcher.prepare(
                    chat_id=chat_id,
                    user=user,
                    text=queued.text,
                    upload_ids=list(queued.upload_ids),
                    client_id=None,
                    review=context.review,
                    quote=context.quote,
                    origin_message_id=context.origin_message_id,
                )
                turn = await self._launcher.create(db, prepared)
                if turn is None:
                    return SendOutcome.REFUSED
                await db.commit()
                await rate_limit.bind_turn(user, turn.id)
                bound_turn_id = turn.id
                await self._launcher.enqueue(turn.id, prepared)
                handed_over = True
                return SendOutcome.STARTED
            except UploadMissing as exc:
                # Its file is gone, so it can never be sent and would block the rest.
                log.warning("message_queue_upload_missing", chat_id=chat_id, upload=exc.upload_id)
                await db.commit()
                return SendOutcome.REFUSED
            except EnqueueFailed:
                # The turn never reached Codex: the message goes back to its
                # place in the queue instead of standing in the chat as failed.
                await self._put_back(db, queued, bound_turn_id)
                return SendOutcome.REFUSED
            except ChatInCall:
                return SendOutcome.REFUSED
            finally:
                if not handed_over:
                    if bound_turn_id is None:
                        await rate_limit.release_turn(user)
                    else:
                        await rate_limit.release_bound_turn(bound_turn_id)

    async def _put_back(self, db: AsyncSession, queued: QueuedMessage, turn_id: int | None) -> None:
        try:
            if turn_id is not None:
                await self._turns.discard_unsent(db, turn_id)
            await self._queue.put_back(db, queued)
            await db.commit()
        except SQLAlchemyError:
            log.exception("message_queue_put_back_failed", chat_id=queued.chat_id)
