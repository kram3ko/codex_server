"""DB persistence для одного TG turn'у — user message → assistant message + events.

Розділено на pre-turn (`persist_user_turn`) і post-turn (`persist_assistant_turn`)
щоб stream/outcome модулі не торкались SQL напряму.
"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SessionLocal
from app.models import EventKind, MessageRole
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.events import Attachment, ToolCallRecord
from app.services.events.default import event_service
from app.services.messages.default import message_service
from app.services.sessions.store import ChatSession
from app.services.turns.default import turn_service
from app.services.uploads.default import upload_service
from app.tg.media import PreparedTurn


async def persist_user_turn(session: ChatSession, prepared: PreparedTurn) -> int:
    """Saves the user's message on its own; returns its id."""
    async with SessionLocal() as db:
        message_id = await record_user_message(db, session, prepared)
        await db.commit()
        return message_id


async def record_user_message(
    db: AsyncSession, session: ChatSession, prepared: PreparedTurn
) -> int:
    """Adds the user's message to the caller's transaction, so it is kept only
    together with the turn that answers it."""
    meta: dict[str, Any] = {}
    if prepared.upload_ids:
        meta["upload_ids"] = list(prepared.upload_ids)
    if prepared.reply_to_message_id is not None:
        meta["reply_to_message_id"] = prepared.reply_to_message_id
    if prepared.quoted_text is not None:
        meta["quoted_text"] = prepared.quoted_text
    msg = await message_service.append(
        db,
        session.db_chat_id,
        MessageRole.USER,
        prepared.text,
        meta=meta or None,
    )
    await event_service.emit(
        db,
        EventKind.TURN_STARTED,
        chat_id=session.db_chat_id,
        user_id=session.db_user_id,
        payload={
            "text_len": len(prepared.text),
            "attachments": len(prepared.attachments),
        },
    )
    return msg.id


async def persist_assistant_turn(
    session: ChatSession,
    final_text: str,
    attachments: list[Attachment],
    tool_calls: list[ToolCallRecord],
    *,
    partial: bool = False,
    turn_id: int | None = None,
) -> None:
    async with SessionLocal() as db:
        uploads = await upload_service.attachment_meta(
            db,
            chat_id=session.db_chat_id,
            user_id=session.db_user_id,
            attachments=attachments,
        )
        meta = _build_assistant_meta(tool_calls, uploads, partial=partial)
        msg = await message_service.append(
            db,
            session.db_chat_id,
            MessageRole.ASSISTANT,
            final_text,
            meta=meta,
        )
        if turn_id is not None:
            await turn_service.attach_assistant_message(db, turn_id, msg.id)
        await event_service.emit(
            db,
            EventKind.TURN_FAILED if partial else EventKind.TURN_COMPLETED,
            chat_id=session.db_chat_id,
            user_id=session.db_user_id,
            payload=_build_turn_payload(
                final_text, tool_calls, sum(map(len, uploads.values())), partial=partial
            ),
        )
        await db.commit()


def _build_assistant_meta(
    tool_calls: list[ToolCallRecord],
    uploads: dict[str, list[int]],
    *,
    partial: bool,
) -> dict[str, Any] | None:
    meta: dict[str, Any] = {}
    if partial:
        meta["partial"] = True
    if tool_calls:
        meta["calls"] = tool_calls
    meta.update(uploads)
    return meta or None


def _build_turn_payload(
    final_text: str,
    tool_calls: list[ToolCallRecord],
    upload_count: int,
    *,
    partial: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "final_text_len": len(final_text),
        "tool_calls": len(tool_calls),
        "uploads": upload_count,
    }
    if partial:
        payload["reason"] = CodexErrorCode.STREAM_DROPPED
    return payload
