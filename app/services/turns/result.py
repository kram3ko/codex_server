from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SessionLocal
from app.models import (
    TURN_TERMINAL_STATUSES,
    Chat,
    EventKind,
    Message,
    MessageRole,
    Turn,
    TurnStatus,
)
from app.services.codex.collector import StreamCollector
from app.services.codex.events import CodexItem, CodexNotif, translate_notification
from app.services.codex.snapshot import CodexTurnSnapshot
from app.services.codex.transport import Notification
from app.services.events.default import event_service
from app.services.messages.default import message_service
from app.services.turns.default import turn_service
from app.services.turns.schemas import TurnResult
from app.services.turns.status_map import map_codex_turn_status
from app.services.uploads.default import upload_service


def collect_snapshot(snapshot: CodexTurnSnapshot) -> StreamCollector:
    collector = StreamCollector()
    messages = [i for i in snapshot.items if i.get("type") == CodexItem.AGENT_MESSAGE]
    final = [i for i in messages if i.get("phase") == "final_answer"]
    collector.final_text = "\n\n".join(i.get("text", "") for i in (final or messages))
    for item in snapshot.items:
        if item.get("type") in (CodexItem.USER_MESSAGE, CodexItem.AGENT_MESSAGE):
            continue
        for method in (CodexNotif.ITEM_STARTED, CodexNotif.ITEM_COMPLETED):
            event = translate_notification(Notification(method=method, params={"item": item}), "")
            if event is not None:
                collector.absorb(event)
    return collector


async def persist_recovered_turn(turn_id: int, snapshot: CodexTurnSnapshot) -> bool:
    status = map_codex_turn_status(snapshot.status)
    if status is None or status == TurnStatus.RUNNING:
        return False
    collector = collect_snapshot(snapshot)
    async with SessionLocal() as db:
        turn = await db.get(Turn, turn_id, with_for_update=True)
        if turn is None or turn.status not in (TurnStatus.STARTING, TurnStatus.RUNNING):
            return False
        if turn.codex_turn_id != snapshot.id:
            return False
        await persist_result(
            db,
            TurnResult(
                text=collector.final_text,
                tool_calls=collector.tool_calls,
                attachments=collector.attachments,
                notices=collector.notices,
                status=status,
                recovered=True,
                error_code=None if status == TurnStatus.COMPLETED else f"codex_{snapshot.status}",
                error_detail=(snapshot.error or {}).get("message"),
            ),
            chat_id=turn.chat_id,
            user_id=turn.user_id,
            turn=turn,
        )
        await db.commit()
    return True


async def persist_result(
    db: AsyncSession,
    result: TurnResult,
    *,
    chat_id: int,
    user_id: int,
    turn: Turn | None,
    partial_msg_ids: Sequence[int] = (),
) -> Message | None:
    """Caller locks the turn row; message and terminal state commit together."""
    if result.status not in TURN_TERMINAL_STATUSES:
        raise ValueError("turn result must be terminal")
    message = None
    if turn is not None:
        await db.execute(select(Chat.id).where(Chat.id == chat_id).with_for_update())
        if turn.assistant_message_id is not None:
            message = await db.get(Message, turn.assistant_message_id)
        if turn.status not in (TurnStatus.STARTING, TurnStatus.RUNNING):
            if message is not None:
                await message_service.delete_many(db, partial_msg_ids)
                await message_service.delete_turn_partials(db, chat_id, turn.id)
            return message
    inserts = message is None and bool(
        result.status == TurnStatus.COMPLETED or result.text or result.attachments
    )
    # An inserted row carries the whole turn text, so earlier streamed
    # segments would duplicate it; on COMPLETED a late worker may also have
    # segments inserted after recovery already swept the tagged ones.
    if inserts or result.status == TurnStatus.COMPLETED:
        await message_service.delete_many(db, partial_msg_ids)
        if turn is not None:
            await message_service.delete_turn_partials(db, chat_id, turn.id)
    if inserts:
        uploads = await upload_service.attachment_meta(
            db, chat_id=chat_id, user_id=user_id, attachments=result.attachments
        )
        meta: dict[str, Any] = {}
        if result.tool_calls:
            meta["calls"] = result.tool_calls
        if result.notices:
            meta["notices"] = result.notices
        meta.update(uploads)
        if result.client_id:
            meta["client_id"] = result.client_id
        if result.status != TurnStatus.COMPLETED:
            meta["partial"] = True
        if turn is not None:
            meta["turn_id"] = turn.id
        message = await message_service.append(
            db, chat_id, MessageRole.ASSISTANT, result.text, meta=meta or None
        )
    if turn is not None:
        if message is not None:
            await turn_service.attach_assistant_message(db, turn.id, message.id)
        await turn_service.finalize_once(
            db,
            turn.id,
            result.status,
            error_code=result.error_code,
            error_detail=result.error_detail,
        )
    kind = {
        TurnStatus.COMPLETED: EventKind.TURN_COMPLETED,
        TurnStatus.FAILED: EventKind.TURN_FAILED,
        TurnStatus.CANCELLED: EventKind.TURN_INTERRUPTED,
    }[result.status]
    await event_service.emit(
        db,
        kind,
        chat_id=chat_id,
        user_id=user_id,
        payload={
            "final_text_len": len(result.text),
            "tool_calls": len(result.tool_calls),
            "uploads": sum(
                len((message.meta or {}).get(k, [])) for k in ("upload_ids", "file_upload_ids")
            )
            if message
            else 0,
            "recovered": result.recovered,
        },
    )
    return message
