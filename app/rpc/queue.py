"""QueueService — messages lined up behind a chat's running turn."""

from typing import override

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import common_pb2, queue_pb2
from app.grpc_generated.codex.v1.queue_connect import QueueService as QueueProtocol
from app.models import ChatSource, QueuedMessage
from app.rpc._auth import require_user
from app.rpc._mappers import to_ts
from app.rpc.chat.guards import load_chat_owned
from app.services.message_queue.default import message_queue
from app.services.message_queue.drain import SendOutcome
from app.services.message_queue.service import QueueFull
from app.services.turns.default import turn_service
from app.services.turns.tasks import queue_drain
from app.services.uploads.default import upload_service


class QueueRPC(QueueProtocol):
    @override
    async def queue_message(
        self,
        request: queue_pb2.QueueMessageRequest,
        ctx: RequestContext,
    ) -> queue_pb2.QueuedMessage:
        user = await require_user(ctx)
        text = request.text.strip()
        if not text and not request.upload_ids:
            raise ConnectError(Code.INVALID_ARGUMENT, "text is required")
        async with SessionLocal() as db:
            await load_chat_owned(db, request.chat_id, user.id, expected_source=ChatSource.WEB)
            for upload_id in request.upload_ids:
                if await upload_service.get(db, upload_id, user_id=user.id) is None:
                    raise ConnectError(Code.NOT_FOUND, f"upload {upload_id} not found")
            try:
                row = await message_queue.add(
                    db,
                    chat_id=request.chat_id,
                    user_id=user.id,
                    text=text,
                    upload_ids=list(request.upload_ids),
                )
            except QueueFull as exc:
                raise ConnectError(Code.RESOURCE_EXHAUSTED, str(exc)) from exc
            await db.commit()
            queued = _to_pb(row)
            idle = await turn_service.get_active_for_chat(db, request.chat_id) is None
        if idle:
            await queue_drain.send_next(request.chat_id)
        return queued

    @override
    async def list_queued_messages(
        self,
        request: queue_pb2.ListQueuedMessagesRequest,
        ctx: RequestContext,
    ) -> queue_pb2.ListQueuedMessagesResponse:
        user = await require_user(ctx)
        async with SessionLocal() as db:
            await load_chat_owned(db, request.chat_id, user.id)
            rows = await message_queue.list(db, request.chat_id)
        return queue_pb2.ListQueuedMessagesResponse(messages=[_to_pb(row) for row in rows])

    @override
    async def delete_queued_message(
        self,
        request: queue_pb2.DeleteQueuedMessageRequest,
        ctx: RequestContext,
    ) -> common_pb2.Empty:
        user = await require_user(ctx)
        async with SessionLocal() as db:
            await load_chat_owned(db, request.chat_id, user.id)
            await message_queue.remove(db, request.chat_id, request.id)
            await db.commit()
        return common_pb2.Empty()

    @override
    async def send_queued(
        self,
        request: queue_pb2.SendQueuedRequest,
        ctx: RequestContext,
    ) -> queue_pb2.SendQueuedResponse:
        user = await require_user(ctx)
        async with SessionLocal() as db:
            await load_chat_owned(db, request.chat_id, user.id, expected_source=ChatSource.WEB)
        outcome = await queue_drain.send_next(request.chat_id)
        return queue_pb2.SendQueuedResponse(started=outcome is SendOutcome.STARTED)


def _to_pb(row: QueuedMessage) -> queue_pb2.QueuedMessage:
    return queue_pb2.QueuedMessage(
        id=row.id,
        chat_id=row.chat_id,
        text=row.text,
        upload_ids=row.upload_ids,
        created_at=to_ts(row.created_at),
    )
