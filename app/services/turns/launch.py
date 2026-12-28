"""Starting a web turn: the user's message, the turn row and the worker job.

The send RPC and the message queue both go through here, so a queued
message takes the same steps as one sent by hand.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import structlog
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession
from taskiq import AsyncBroker, AsyncTaskiqDecoratedTask
from taskiq.exceptions import TaskiqError

from app.db.base import SessionLocal
from app.models import EventKind, MessageRole, TurnStatus, User, UserRole
from app.services.chats.gate import hold_chat
from app.services.codex.review import REVIEW_META_KEY, ReviewTarget
from app.services.codex.sidecar import SidecarName
from app.services.events.default import event_service
from app.services.messages.default import message_service
from app.services.turns.attachments import NO_UPLOADS, ResolvedUploads, resolve_uploads
from app.services.turns.default import turn_service
from app.services.turns.schemas import TurnCreate, TurnRow
from app.services.uploads.default import workspace_uploads
from app.services.voice_calls.lock import CallLock

FILES_ONLY_TEXT = "Open the attached files and answer based on them."
ENQUEUE_FAILED_CODE = "enqueue_failed"
_ENQUEUE_ERRORS = (TaskiqError, RedisError, OSError, ValueError)

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class PreparedTurn:
    chat_id: int
    user_id: int
    text: str
    uploads: ResolvedUploads
    sidecar: SidecarName
    client_id: str | None
    review: ReviewTarget | None = None

    @property
    def steerable(self) -> bool:
        """Plain text can join a running turn; files and reviews need one of their own."""
        return not self.has_uploads and self.review is None

    @property
    def prompt(self) -> str:
        """What Codex gets: the user's text and where their files lie in the workspace."""
        mentions = workspace_uploads.format_mentions(self.uploads.file_paths)
        if not mentions:
            return self.text
        return f"{self.text}\n\n{mentions}" if self.text else mentions

    @property
    def voice_reply(self) -> bool:
        return bool(self.uploads.audio_ids)

    @property
    def has_uploads(self) -> bool:
        uploads = self.uploads
        return bool(uploads.image_urls or uploads.file_paths or uploads.audio_ids)

    def message_meta(self) -> dict[str, Any] | None:
        meta: dict[str, Any] = {}
        if self.uploads.image_ids:
            meta["upload_ids"] = list(self.uploads.image_ids)
        if self.uploads.audio_ids:
            meta["audio_upload_ids"] = list(self.uploads.audio_ids)
        if self.uploads.file_ids:
            meta["file_upload_ids"] = list(self.uploads.file_ids)
        if self.review is not None:
            meta[REVIEW_META_KEY] = self.review.model_dump(mode="json")
        return meta or None


class ChatInCall(Exception):
    """A voice call holds the chat; text waits until it ends."""


class EnqueueFailed(Exception):
    """The worker job was not accepted; the turn is already closed as failed."""


class TurnLauncher:
    def __init__(
        self,
        task: AsyncTaskiqDecoratedTask[..., Any],
        broker: Callable[[], AsyncBroker],
        calls: CallLock,
    ) -> None:
        self._task = task
        self._broker = broker
        self._calls = calls

    async def prepare(
        self,
        *,
        chat_id: int,
        user: User,
        text: str,
        upload_ids: list[int],
        client_id: str | None,
        review: ReviewTarget | None = None,
    ) -> PreparedTurn:
        if review is not None:
            return PreparedTurn(
                chat_id=chat_id,
                user_id=user.id,
                text=review.label(),
                uploads=NO_UPLOADS,
                sidecar=_sidecar_of(user),
                client_id=client_id,
                review=review,
            )
        uploads = await resolve_uploads(upload_ids, user_id=user.id, chat_id=chat_id)
        if not text and (uploads.image_urls or uploads.file_paths):
            text = FILES_ONLY_TEXT
        return PreparedTurn(
            chat_id=chat_id,
            user_id=user.id,
            text=text,
            uploads=uploads,
            sidecar=_sidecar_of(user),
            client_id=client_id,
        )

    async def create(self, db: AsyncSession, prepared: PreparedTurn) -> TurnRow | None:
        """Adds the user's message and the turn; the caller commits.

        None means the chat already has an active turn, and the session has
        been rolled back. ChatInCall leaves the rollback to the caller.
        """
        await hold_chat(db, prepared.chat_id)
        if await self._calls.held(prepared.chat_id):
            raise ChatInCall("a voice call is on in this chat")
        user_message = await message_service.append(
            db,
            prepared.chat_id,
            MessageRole.USER,
            prepared.text,
            meta=prepared.message_meta(),
        )
        turn = await turn_service.try_create_starting(
            db,
            TurnCreate(
                chat_id=prepared.chat_id,
                user_id=prepared.user_id,
                user_message_id=user_message.id,
                sidecar=prepared.sidecar,
            ),
        )
        if turn is None:
            log.warning("turn_create_race_lost", chat_id=prepared.chat_id)
            return None
        await event_service.emit(
            db,
            EventKind.TURN_STARTED,
            chat_id=prepared.chat_id,
            user_id=prepared.user_id,
            payload={
                "turn_id": turn.id,
                "text_len": len(prepared.text),
                "attachments": len(prepared.uploads.image_urls),
                "files": len(prepared.uploads.file_paths),
            },
        )
        return turn

    async def enqueue(self, turn_id: int, prepared: PreparedTurn) -> None:
        try:
            await (
                self._task.kicker()
                .with_broker(self._broker())
                .kiq(
                    turn_id,
                    text=prepared.prompt,
                    image_urls=list(prepared.uploads.image_urls),
                    voice_reply=prepared.voice_reply,
                    client_id=prepared.client_id,
                )
            )
        except _ENQUEUE_ERRORS as exc:
            log.exception("turn_enqueue_failed", turn_id=turn_id)
            async with SessionLocal() as db:
                await turn_service.finalize_once(
                    db,
                    turn_id,
                    TurnStatus.FAILED,
                    error_code=ENQUEUE_FAILED_CODE,
                    error_detail=str(exc),
                )
                await db.commit()
            raise EnqueueFailed(str(exc)) from exc


def _sidecar_of(user: User) -> SidecarName:
    return SidecarName.ADMIN if user.role is UserRole.ADMIN else SidecarName.GUEST
