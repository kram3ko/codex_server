"""What becomes of a message sent while the chat already has a turn running.

The panel and Telegram go through here alike. Plain text joins the running
turn (steer); if Codex does not take it, or the message brings files or a
review, it waits in the chat's queue. A running turn is never stopped on the
user's behalf.
"""

import contextlib
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Any

import structlog
import websockets
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MessageRole, TurnStatus
from app.services.codex import codex_remote
from app.services.codex.client import StaleSidecarTurnError
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.runner import quarantine_thread
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError
from app.services.message_queue.service import MessageQueueService
from app.services.messages.service import MessageService
from app.services.turns import lease
from app.services.turns.launch import PreparedTurn, TurnContext
from app.services.turns.recovery import reconcile_if_stale, recover_turn
from app.services.turns.schemas import TurnRow
from app.services.turns.service import TurnService

CONTROL_ERRORS = (AppServerError, websockets.WebSocketException, OSError, TimeoutError)
STEERED_META_KEY = "steered"

log = structlog.get_logger(__name__)


class Offered(StrEnum):
    # No turn runs: the caller starts one.
    IDLE = "idle"
    STEERED = "steered"
    QUEUED = "queued"


class ActiveTurns:
    def __init__(
        self,
        turns: TurnService,
        messages: MessageService,
        queue: MessageQueueService,
        sessions: Callable[[], AsyncSession],
        send_next: Callable[[int], Awaitable[Any]],
    ) -> None:
        self._turns = turns
        self._messages = messages
        self._queue = queue
        self._sessions = sessions
        self._send_next = send_next

    async def running(self, chat_id: int) -> TurnRow | None:
        """The chat's turn, if one truly runs: a stale or orphaned one is closed."""
        async with self._sessions() as db:
            active = await self._turns.get_active_for_chat(db, chat_id)
        if active is not None and await reconcile_if_stale(active):
            return None
        # A missing worker lease does not mean Codex has stopped generating.
        if (
            active is not None
            and active.codex_turn_id is not None
            and not await lease.exists(active.id)
        ):
            log.warning("turn_zombie_no_lease", chat_id=chat_id, turn_id=active.id)
            if await recover_turn(active.id):
                return None
        return active

    async def offer(self, prepared: PreparedTurn, upload_ids: list[int]) -> Offered:
        """Steers the running turn or queues the message; IDLE if nothing runs.

        Raises QueueFull when the message cannot wait either.
        """
        active = await self.running(prepared.chat_id)
        if active is None:
            return Offered.IDLE
        if prepared.steerable and await self._steer(
            active, prepared.prompt, prepared.text, prepared.context
        ):
            return Offered.STEERED
        if await self.running(prepared.chat_id) is None:
            return Offered.IDLE
        await self.enqueue(
            prepared.chat_id, prepared.user_id, prepared.text, upload_ids, prepared.context
        )
        return Offered.QUEUED

    async def steer(self, chat_id: int, text: str) -> bool:
        active = await self.running(chat_id)
        return active is not None and await self._steer(active, text, text, TurnContext())

    async def enqueue(
        self,
        chat_id: int,
        user_id: int,
        text: str,
        upload_ids: list[int],
        context: TurnContext | None = None,
    ) -> None:
        """Queues the message with its context; it goes at once if the chat went idle meanwhile."""
        async with self._sessions() as db:
            await self._queue.add(
                db,
                chat_id=chat_id,
                user_id=user_id,
                text=text,
                upload_ids=upload_ids,
                meta=(context or TurnContext()).to_meta(),
            )
            await db.commit()
            idle = await self._turns.get_active_for_chat(db, chat_id) is None
        if idle:
            await self._send_next(chat_id)

    async def interrupt(self, chat_id: int) -> bool:
        """Asks Codex to stop the chat's turn; the worker closes it when it does."""
        active = await self.running(chat_id)
        if active is None or active.codex_turn_id is None:
            return False
        try:
            return await codex_remote.send_interrupt_turn_id(
                _is_admin(active),
                thread_id=active.codex_thread_id,
                turn_id=active.codex_turn_id,
            )
        except StaleSidecarTurnError as exc:
            await self._close_stale(active, exc)
        except CONTROL_ERRORS as exc:
            log.warning("turn_interrupt_failed", chat_id=chat_id, error=str(exc))
        return False

    async def _steer(self, active: TurnRow, prompt: str, text: str, context: TurnContext) -> bool:
        if active.codex_turn_id is None:
            return False
        try:
            accepted = await codex_remote.send_steer_by_ids(
                chat_id=active.chat_id,
                is_admin=_is_admin(active),
                thread_id=active.codex_thread_id,
                codex_turn_id=active.codex_turn_id,
                text=prompt,
            )
        except StaleSidecarTurnError as exc:
            await self._close_stale(active, exc)
            return False
        except CONTROL_ERRORS as exc:
            log.warning("turn_steer_failed", chat_id=active.chat_id, error=str(exc))
            return False
        if not accepted:
            return False
        async with self._sessions() as db:
            await self._messages.append(
                db,
                active.chat_id,
                MessageRole.USER,
                text,
                meta={**context.to_meta(), STEERED_META_KEY: True},
            )
            await db.commit()
        # Counted only once the message is saved, so the reply split at this
        # point always lands after it.
        await codex_remote.bump_steer_count(active.id)
        return True

    async def _close_stale(self, turn: TurnRow, exc: StaleSidecarTurnError) -> None:
        """Codex holds another turn than ours: stop it, drop the thread, close ours."""
        log.warning(
            "stale_sidecar_turn",
            chat_id=turn.chat_id,
            turn_id=turn.id,
            expected_turn_id=exc.expected_turn_id,
            actual_turn_id=exc.actual_turn_id,
        )
        with contextlib.suppress(*CONTROL_ERRORS, StaleSidecarTurnError):
            await codex_remote.send_interrupt_turn_id(
                _is_admin(turn), thread_id=turn.codex_thread_id, turn_id=exc.actual_turn_id
            )
        await quarantine_thread(turn.codex_thread_id)
        async with self._sessions() as db:
            await self._turns.finalize_once(
                db,
                turn.id,
                TurnStatus.FAILED,
                error_code=CodexErrorCode.STALE_ACTIVE_TURN,
                error_detail=f"sidecar held {exc.actual_turn_id}",
            )
            await db.commit()


def _is_admin(turn: TurnRow) -> bool:
    return SidecarName.normalize(turn.sidecar) is SidecarName.ADMIN
