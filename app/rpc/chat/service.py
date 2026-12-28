"""ChatRPC — тонкі handler'и для ChatService. Turn-as-a-Job: handler створює
`turns` row + спавнить bg runner; стрім читається з per-turn Redis stream."""

import contextlib
from collections.abc import AsyncIterator
from typing import Any, override

import structlog
import websockets
from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext
from pydantic import ValidationError
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2, common_pb2
from app.grpc_generated.codex.v1.chat_connect import ChatService as ChatProtocol
from app.http_runtime import draining
from app.models import (
    TURN_TERMINAL_STATUSES,
    ChatSource,
    Message,
    MessageRole,
    Turn,
    TurnStatus,
    User,
    UserRole,
)
from app.rpc._auth import require_user
from app.rpc._mappers import chat_to_pb, message_to_pb
from app.rpc.chat import manage
from app.rpc.chat.guards import load_chat_owned, resolve_limit
from app.rpc.chat.mappers import codex_usage_to_pb, error_event
from app.services import chat_activity, rate_limit
from app.services.cache.default import cache
from app.services.chat_deletion.default import chat_deletion
from app.services.chat_deletion.service import DeletedChatBusy, DeletedChatMissing
from app.services.chats.default import chat_service
from app.services.codex import codex_remote
from app.services.codex.client import StaleSidecarTurnError
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.review import ReviewKind, ReviewTarget
from app.services.codex.runner import quarantine_thread
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError
from app.services.codex_usage import poller as usage_poller
from app.services.messages.default import message_service
from app.services.turns import lease as turn_lease
from app.services.turns.attachments import UploadMissing
from app.services.turns.default import turn_service, turn_stream
from app.services.turns.launch import ChatInCall, EnqueueFailed, PreparedTurn
from app.services.turns.recovery import reconcile_if_stale, recover_turn
from app.services.turns.schemas import TurnRow
from app.services.turns.tasks import turn_launcher

# OS / WS / JSON-RPC / connect-timeout — типовий network-помилковий пакет.
# How often an idle stream looks at the drain flag, so a stop is not left
# waiting for the next message.
_DRAIN_POLL_SECONDS = 1

_CONTROL_RPC_ERRORS = (
    AppServerError,
    websockets.WebSocketException,
    OSError,
    TimeoutError,
)

_REVIEW_KIND_FROM_PB = {
    chat_pb2.REVIEW_KIND_UNCOMMITTED: ReviewKind.UNCOMMITTED,
    chat_pb2.REVIEW_KIND_BASE_BRANCH: ReviewKind.BASE_BRANCH,
    chat_pb2.REVIEW_KIND_COMMIT: ReviewKind.COMMIT,
    chat_pb2.REVIEW_KIND_CUSTOM: ReviewKind.CUSTOM,
}

log = structlog.get_logger(__name__)


class ChatRPC(ChatProtocol):
    @override
    async def list_chats(
        self,
        request: chat_pb2.ListChatsRequest,
        ctx: RequestContext,
    ) -> chat_pb2.ListChatsResponse:
        user = await require_user(ctx)
        limit = resolve_limit(request.pagination)
        async with SessionLocal() as db:
            chats = await chat_service.list_for_user(
                db, user.id, limit=limit, archived=request.archived
            )
            active_by_chat = await turn_service.active_ids_by_chat_for_user(db, user.id)
        return chat_pb2.ListChatsResponse(
            chats=[chat_to_pb(c, active_turn_id=active_by_chat.get(c.id)) for c in chats]
        )

    @override
    async def set_chat_pinned(
        self, request: chat_pb2.SetChatPinnedRequest, ctx: RequestContext
    ) -> chat_pb2.Chat:
        return await manage.set_pinned(await require_user(ctx), request.chat_id, request.pinned)

    @override
    async def set_chat_archived(
        self, request: chat_pb2.SetChatArchivedRequest, ctx: RequestContext
    ) -> chat_pb2.Chat:
        return await manage.set_archived(await require_user(ctx), request.chat_id, request.archived)

    @override
    async def list_projects(
        self, request: chat_pb2.ListProjectsRequest, ctx: RequestContext
    ) -> chat_pb2.ListProjectsResponse:
        return await manage.list_projects(await require_user(ctx))

    @override
    async def set_chat_project(
        self, request: chat_pb2.SetChatProjectRequest, ctx: RequestContext
    ) -> chat_pb2.Chat:
        project = request.project if request.HasField("project") else None
        return await manage.set_project(
            await require_user(ctx), request.chat_id, project, list(request.related_projects)
        )

    @override
    async def search_chats(
        self, request: chat_pb2.SearchChatsRequest, ctx: RequestContext
    ) -> chat_pb2.SearchChatsResponse:
        return await manage.search(await require_user(ctx), request)

    @override
    async def fork_chat(
        self, request: chat_pb2.ForkChatRequest, ctx: RequestContext
    ) -> chat_pb2.Chat:
        return await manage.fork(await require_user(ctx), request.chat_id, request.message_id)

    @override
    async def revert_chat(
        self, request: chat_pb2.RevertChatRequest, ctx: RequestContext
    ) -> chat_pb2.RevertChatResponse:
        return await manage.revert(await require_user(ctx), request.chat_id, request.message_id)

    @override
    async def create_chat(
        self,
        request: chat_pb2.CreateChatRequest,
        ctx: RequestContext,
    ) -> chat_pb2.Chat:
        user = await require_user(ctx)
        title = request.title.strip() or None
        async with SessionLocal() as db:
            chat = await chat_service.create_web_chat(db, user.id)
            if title is None:
                # `count_web_for_user` уже включає щойно створений рядок (flush),
                # тому це той самий номер що буде показано юзеру.
                count = await chat_service.count_web_for_user(db, user.id)
                title = f"Chat {count}"
            chat.title = title
            await db.commit()
            await db.refresh(chat)
            return chat_to_pb(chat)

    @override
    async def get_chat(
        self,
        request: chat_pb2.GetChatRequest,
        ctx: RequestContext,
    ) -> chat_pb2.Chat:
        user = await require_user(ctx)
        async with SessionLocal() as db:
            chat = await load_chat_owned(db, request.chat_id, user.id)
            active = await turn_service.get_active_for_chat(db, chat.id)
        return chat_to_pb(chat, active_turn_id=active.id if active else None)

    @override
    async def rename_chat(
        self,
        request: chat_pb2.RenameChatRequest,
        ctx: RequestContext,
    ) -> chat_pb2.Chat:
        user = await require_user(ctx)
        new_title: str | None = request.title.strip() or None
        async with SessionLocal() as db:
            chat = await load_chat_owned(db, request.chat_id, user.id)
            chat.title = new_title
            await db.commit()
            await db.refresh(chat)
            active = await turn_service.get_active_for_chat(db, chat.id)
            return chat_to_pb(chat, active_turn_id=active.id if active else None)

    @override
    async def delete_chat(
        self,
        request: chat_pb2.DeleteChatRequest,
        ctx: RequestContext,
    ) -> common_pb2.Empty:
        user = await require_user(ctx)
        try:
            await chat_deletion.delete(user, request.chat_id)
        except DeletedChatMissing as exc:
            raise ConnectError(Code.NOT_FOUND, str(exc)) from exc
        except DeletedChatBusy as exc:
            raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
        return common_pb2.Empty()

    @override
    async def run_turn(
        self,
        request: chat_pb2.RunTurnRequest,
        ctx: RequestContext,
    ) -> AsyncIterator[chat_pb2.ChatEvent]:
        user = await require_user(ctx)
        text = request.text.strip()
        try:
            review = _review_of(request)
        except ValidationError as exc:
            raise ConnectError(Code.INVALID_ARGUMENT, str(exc)) from exc
        if not text and not request.upload_ids and review is None:
            yield error_event(CodexErrorCode.EMPTY_TEXT, "text is required")
            return

        try:
            await rate_limit.reserve_turn(user)
        except rate_limit.RateLimited as exc:
            yield error_event(CodexErrorCode.RATE_LIMITED, str(exc))
            return

        worker_owns_rate_limit = False
        bound_turn_id: int | None = None
        try:
            prepared = await _prepare_run_turn(request, text, user, review)

            active_event = await _handle_active_turn(prepared)
            if active_event is not None:
                yield active_event
                return

            try:
                turn = await _create_web_turn(prepared)
            except ChatInCall as exc:
                yield error_event(CodexErrorCode.TURN_BUSY, str(exc))
                return
            if turn is None:
                yield error_event(
                    CodexErrorCode.TURN_BUSY, "another turn is starting for this chat"
                )
                return

            await rate_limit.bind_turn(user, turn.id)
            bound_turn_id = turn.id

            try:
                await turn_launcher.enqueue(turn.id, prepared)
            except EnqueueFailed as exc:
                yield error_event(CodexErrorCode.CODEX_ERROR, f"enqueue failed: {exc}")
                return
            worker_owns_rate_limit = True

            yield chat_pb2.ChatEvent(
                turn_started=chat_pb2.TurnStartedEvent(
                    turn_id=turn.id, user_message_id=turn.user_message_id
                )
            )

            async for event in turn_stream.tail(turn.id, ""):
                yield event

            terminal = await _terminal_for_turn_id(turn.id)
            if terminal is not None:
                yield terminal
        finally:
            if not worker_owns_rate_limit:
                if bound_turn_id is None:
                    await rate_limit.release_turn(user)
                else:
                    await rate_limit.release_bound_turn(bound_turn_id)

    @override
    async def tail_turn(
        self,
        request: chat_pb2.TailTurnRequest,
        ctx: RequestContext,
    ) -> AsyncIterator[chat_pb2.ChatEvent]:
        """Resume per-turn stream. Якщо `turn_id` set — tail саме його; інакше
        legacy шлях через `get_active_for_chat(chat_id)`."""
        user = await require_user(ctx)
        target_turn: TurnRow | None = None
        if request.HasField("turn_id"):
            async with SessionLocal() as db:
                target_turn = await turn_service.get_by_id(db, request.turn_id)
            if target_turn is None:
                raise ConnectError(Code.NOT_FOUND, f"turn {request.turn_id} not found")
            async with SessionLocal() as db:
                await load_chat_owned(
                    db, target_turn.chat_id, user.id, expected_source=ChatSource.WEB
                )
        else:
            async with SessionLocal() as db:
                await load_chat_owned(db, request.chat_id, user.id, expected_source=ChatSource.WEB)
                target_turn = await turn_service.get_active_for_chat(db, request.chat_id)
            if target_turn is None:
                async with SessionLocal() as db:
                    latest = await _latest_turn_for_chat(db, request.chat_id)
                if latest is not None and latest.status in TURN_TERMINAL_STATUSES:
                    terminal = await _terminal_from_status(latest)
                    if terminal is not None:
                        yield terminal
                return

        if target_turn.status in TURN_TERMINAL_STATUSES:
            terminal = await _terminal_from_status(target_turn)
            if terminal is not None:
                yield terminal
            return

        async for event in turn_stream.tail(target_turn.id, request.after_id):
            yield event
        async with SessionLocal() as db:
            refreshed = await turn_service.get_by_id(db, target_turn.id)
        if refreshed is not None and refreshed.status in TURN_TERMINAL_STATUSES:
            terminal = await _terminal_from_status(refreshed)
            if terminal is not None:
                yield terminal

    @override
    async def interrupt_turn(
        self,
        request: chat_pb2.InterruptTurnRequest,
        ctx: RequestContext,
    ) -> chat_pb2.InterruptTurnResponse:
        user = await require_user(ctx)
        async with SessionLocal() as db:
            chat = await load_chat_owned(
                db, request.chat_id, user.id, expected_source=ChatSource.WEB
            )
            active = await turn_service.get_active_for_chat(db, chat.id)
        if active is None or active.codex_turn_id is None:
            return chat_pb2.InterruptTurnResponse()
        try:
            await codex_remote.send_interrupt_turn_id(
                SidecarName.normalize(active.sidecar) is SidecarName.ADMIN,
                thread_id=active.codex_thread_id,
                turn_id=active.codex_turn_id,
            )
        except StaleSidecarTurnError as exc:
            await _handle_stale_turn(chat.id, active, exc)
        except _CONTROL_RPC_ERRORS as exc:
            log.warning(
                "web_interrupt_rpc_failed",
                chat_id=chat.id,
                user_id=user.id,
                error=str(exc),
            )
        return chat_pb2.InterruptTurnResponse()

    @override
    async def steer_turn(
        self,
        request: chat_pb2.SteerTurnRequest,
        ctx: RequestContext,
    ) -> chat_pb2.SteerTurnResponse:
        user = await require_user(ctx)
        text = request.text.strip()
        if not text:
            return chat_pb2.SteerTurnResponse(accepted=False)
        async with SessionLocal() as db:
            chat = await load_chat_owned(
                db, request.chat_id, user.id, expected_source=ChatSource.WEB
            )
            active = await turn_service.get_active_for_chat(db, chat.id)
        if active is None or active.codex_turn_id is None:
            return chat_pb2.SteerTurnResponse(accepted=False)
        try:
            accepted = await codex_remote.send_steer_by_ids(
                chat_id=chat.id,
                is_admin=SidecarName.normalize(active.sidecar) is SidecarName.ADMIN,
                thread_id=active.codex_thread_id,
                codex_turn_id=active.codex_turn_id,
                text=text,
            )
        except StaleSidecarTurnError as exc:
            await _handle_stale_turn(chat.id, active, exc)
            return chat_pb2.SteerTurnResponse(accepted=False)
        except _CONTROL_RPC_ERRORS as exc:
            log.warning("web_steer_rpc_failed", chat_id=chat.id, error=str(exc))
            return chat_pb2.SteerTurnResponse(accepted=False)
        if accepted:
            async with SessionLocal() as db:
                await message_service.append(
                    db, chat.id, MessageRole.USER, text, meta={"steered": True}
                )
                await db.commit()
            # Bump ПІСЛЯ persist — гарантує що stream-loop persist-segment
            # завжди має id > USER steer message id (chronology stable).
            await codex_remote.bump_steer_count(active.id)
        return chat_pb2.SteerTurnResponse(accepted=accepted)

    @override
    async def stream_chat_activity(
        self,
        request: chat_pb2.StreamChatActivityRequest,
        ctx: RequestContext,
    ) -> AsyncIterator[chat_pb2.ChatActivityEvent]:
        del request
        user = await require_user(ctx)
        channel = chat_activity.channel_for_user(user.id)
        pubsub = cache.current().pubsub()
        await pubsub.subscribe(channel)
        try:
            # Ready only once Redis confirms: a publish before that would be missed.
            while (confirmed := await pubsub.get_message(timeout=_DRAIN_POLL_SECONDS)) is None or (
                confirmed.get("type") != "subscribe"
            ):
                if draining.is_set():
                    return
            yield chat_pb2.ChatActivityEvent(ready=chat_pb2.ChatActivityReady())
            while not draining.is_set():
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=_DRAIN_POLL_SECONDS
                )
                if message is None or message.get("type") != "message":
                    continue
                payload = chat_activity.deserialize(message["data"])
                if payload is None:
                    continue
                event = _chat_activity_to_pb(payload)
                if event is not None:
                    yield event
        finally:
            with contextlib.suppress(RedisError, OSError):
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()

    @override
    async def stream_codex_usage(
        self,
        request: chat_pb2.StreamCodexUsageRequest,
        ctx: RequestContext,
    ) -> AsyncIterator[chat_pb2.CodexUsage]:
        del request
        user = await require_user(ctx)
        sidecar = SidecarName.ADMIN if user.role == UserRole.ADMIN else SidecarName.GUEST
        channel = usage_poller.channel_for(sidecar)
        snapshot_key = usage_poller.snapshot_key(sidecar)

        # Subscribe ПЕРЕД read snapshot щоб publish між цими двома операціями
        # не загубився (raceless bootstrap). Перший frame завжди yield-имо —
        # `CodexUsage()` empty якщо snapshot ще нема (UI вийде з "loading" у
        # "no data" замість вічного spinner).
        pubsub = cache.current().pubsub()
        await pubsub.subscribe(channel)
        try:
            raw = await cache.current().get(snapshot_key)
            bootstrap_usage = usage_poller.deserialize(raw) if raw is not None else None
            yield (
                codex_usage_to_pb(bootstrap_usage)
                if bootstrap_usage is not None
                else chat_pb2.CodexUsage()
            )
            while not draining.is_set():
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=_DRAIN_POLL_SECONDS
                )
                if message is None or message.get("type") != "message":
                    continue
                usage = usage_poller.deserialize(message["data"])
                if usage is not None:
                    yield codex_usage_to_pb(usage)
        finally:
            with contextlib.suppress(RedisError, OSError):
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()

    @override
    async def refresh_codex_usage(
        self,
        request: chat_pb2.RefreshCodexUsageRequest,
        ctx: RequestContext,
    ) -> chat_pb2.CodexUsage:
        del request
        user = await require_user(ctx)
        sidecar = SidecarName.ADMIN if user.role == UserRole.ADMIN else SidecarName.GUEST
        # Sync fetch + publish (publish_for пише cache + pub/sub) — інші
        # підписані StreamCodexUsage клієнти теж отримають свіжий snapshot.
        await usage_poller.publish_for(sidecar)
        return await _stored_usage(sidecar)

    @override
    async def use_limit_reset_credit(
        self,
        request: chat_pb2.UseLimitResetCreditRequest,
        ctx: RequestContext,
    ) -> chat_pb2.UseLimitResetCreditResponse:
        del request
        user = await require_user(ctx)
        if user.role != UserRole.ADMIN:
            raise ConnectError(Code.PERMISSION_DENIED, "administrator access required")
        try:
            outcome = await usage_poller.use_reset_credit(SidecarName.ADMIN)
        except AppServerError as exc:
            raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
        except (ValidationError, websockets.WebSocketException, OSError, TimeoutError) as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
        return chat_pb2.UseLimitResetCreditResponse(
            outcome=outcome, usage=await _stored_usage(SidecarName.ADMIN)
        )


async def _stored_usage(sidecar: SidecarName) -> chat_pb2.CodexUsage:
    raw = await cache.current().get(usage_poller.snapshot_key(sidecar))
    usage = usage_poller.deserialize(raw) if raw is not None else None
    return codex_usage_to_pb(usage) if usage is not None else chat_pb2.CodexUsage()


async def _resolve_web_chat(request: chat_pb2.RunTurnRequest, user_id: int) -> int:
    async with SessionLocal() as db:
        if request.HasField("chat_id"):
            chat = await load_chat_owned(
                db, request.chat_id, user_id, expected_source=ChatSource.WEB
            )
            return chat.id
        chat = await chat_service.get_or_create_for_web(db, user_id)
        await db.commit()
        return chat.id


async def _prepare_run_turn(
    request: chat_pb2.RunTurnRequest,
    text: str,
    user: User,
    review: ReviewTarget | None,
) -> PreparedTurn:
    chat_id = await _resolve_web_chat(request, user.id)
    try:
        return await turn_launcher.prepare(
            chat_id=chat_id,
            user=user,
            text=text,
            upload_ids=list(request.upload_ids),
            client_id=request.client_id or None,
            review=review,
        )
    except UploadMissing as exc:
        raise ConnectError(Code.NOT_FOUND, str(exc)) from exc


def _chat_activity_to_pb(payload: dict[str, Any]) -> chat_pb2.ChatActivityEvent | None:
    chat_id = payload.get("chat_id")
    if not isinstance(chat_id, int):
        return None
    try:
        kind = chat_activity.ChatActivityKind(payload.get("kind"))
    except ValueError:
        return None
    if kind is chat_activity.ChatActivityKind.MESSAGE_CHANGED:
        message_id = payload.get("message_id")
        if not isinstance(message_id, int):
            return None
        return chat_pb2.ChatActivityEvent(
            chat_id=chat_id, message_changed=chat_pb2.ChatMessageChanged(message_id=message_id)
        )
    turn_id = payload.get("turn_id")
    if not isinstance(turn_id, int):
        return None
    if kind is chat_activity.ChatActivityKind.STARTED:
        return chat_pb2.ChatActivityEvent(
            chat_id=chat_id, turn_started=chat_pb2.ChatTurnStarted(turn_id=turn_id)
        )
    return chat_pb2.ChatActivityEvent(
        chat_id=chat_id, turn_ended=chat_pb2.ChatTurnEnded(turn_id=turn_id)
    )


async def _handle_active_turn(prepared: PreparedTurn) -> chat_pb2.ChatEvent | None:
    async with SessionLocal() as db:
        active = await turn_service.get_active_for_chat(db, prepared.chat_id)
    if active is not None and await reconcile_if_stale(active):
        active = None
    # A missing worker lease does not mean Codex has stopped generating.
    if (
        active is not None
        and active.codex_turn_id is not None
        and not await turn_lease.exists(active.id)
    ):
        log.warning("turn_zombie_no_lease", chat_id=prepared.chat_id, turn_id=active.id)
        if await recover_turn(active.id):
            active = None
    if active is None:
        return None

    if active.codex_turn_id is None:
        log.warning("turn_active_pending_conflict", chat_id=prepared.chat_id)
        return error_event(
            CodexErrorCode.TURN_BUSY,
            "another turn is starting for this chat",
        )
    if not prepared.steerable:
        log.warning("turn_active_not_steerable", chat_id=prepared.chat_id)
        return error_event(
            CodexErrorCode.TURN_BUSY,
            "previous turn still finishing — retry shortly",
        )

    steer_event = await _try_steer_active_turn(prepared, active)
    if steer_event is not None:
        return steer_event

    interrupted, interrupt_event = await _try_interrupt_active_turn(prepared.chat_id, active)
    if interrupt_event is not None:
        return interrupt_event
    if not interrupted:
        return error_event(
            CodexErrorCode.TURN_BUSY,
            "previous turn still finishing — retry shortly",
        )
    return None


async def _try_steer_active_turn(
    prepared: PreparedTurn,
    active: TurnRow,
) -> chat_pb2.ChatEvent | None:
    # Caller `_handle_active_turn` гарантує що codex_turn_id вже set.
    assert active.codex_turn_id is not None
    try:
        accepted = await codex_remote.send_steer_by_ids(
            chat_id=prepared.chat_id,
            is_admin=SidecarName.normalize(active.sidecar) is SidecarName.ADMIN,
            thread_id=active.codex_thread_id,
            codex_turn_id=active.codex_turn_id,
            text=prepared.text,
        )
    except StaleSidecarTurnError as exc:
        await _handle_stale_turn(prepared.chat_id, active, exc)
        return error_event(
            CodexErrorCode.STALE_ACTIVE_TURN,
            "previous Codex turn is stale; retry shortly",
        )
    except _CONTROL_RPC_ERRORS as exc:
        log.warning(
            "web_inline_steer_rpc_failed",
            chat_id=prepared.chat_id,
            turn_id=active.codex_turn_id,
            error=str(exc),
        )
        return None

    if not accepted:
        return None

    async with SessionLocal() as db:
        await message_service.append(
            db,
            prepared.chat_id,
            MessageRole.USER,
            prepared.text,
            meta={"steered": True},
        )
        await db.commit()
    # Bump steer-count тільки після persist USER row — гарантує stable
    # chronology у stream-loop persist_segment.
    await codex_remote.bump_steer_count(active.id)
    return chat_pb2.ChatEvent(
        done=chat_pb2.DoneEvent(
            chat_id=prepared.chat_id,
            final_text="",
            steered_fallback=True,
        )
    )


async def _try_interrupt_active_turn(
    chat_id: int,
    active: TurnRow,
) -> tuple[bool, chat_pb2.ChatEvent | None]:
    assert active.codex_turn_id is not None  # caller-narrowed
    try:
        interrupted = await codex_remote.send_interrupt_turn_id(
            SidecarName.normalize(active.sidecar) is SidecarName.ADMIN,
            thread_id=active.codex_thread_id,
            turn_id=active.codex_turn_id,
        )
        return interrupted, None
    except StaleSidecarTurnError as exc:
        await _handle_stale_turn(chat_id, active, exc)
        return False, error_event(
            CodexErrorCode.STALE_ACTIVE_TURN,
            "previous Codex turn is stale; retry shortly",
        )
    except _CONTROL_RPC_ERRORS as exc:
        log.warning(
            "web_inline_interrupt_rpc_failed",
            chat_id=chat_id,
            turn_id=active.codex_turn_id,
            error=str(exc),
        )
        return False, None


async def _create_web_turn(prepared: PreparedTurn) -> TurnRow | None:
    async with SessionLocal() as db:
        turn = await turn_launcher.create(db, prepared)
        if turn is not None:
            await db.commit()
        return turn


async def _terminal_for_turn_id(turn_id: int) -> chat_pb2.ChatEvent | None:
    async with SessionLocal() as db:
        turn = await turn_service.get_by_id(db, turn_id)
    if turn is None or turn.status not in TURN_TERMINAL_STATUSES:
        return None
    return await _terminal_from_status(turn)


async def _handle_stale_turn(
    chat_id: int,
    turn: TurnRow,
    exc: StaleSidecarTurnError,
) -> None:
    """Interrupt actual codex turn → quarantine thread → finalize FAILED."""
    log.warning(
        "web_stale_sidecar_turn",
        chat_id=chat_id,
        turn_id=turn.id,
        expected_turn_id=exc.expected_turn_id,
        actual_turn_id=exc.actual_turn_id,
    )
    with contextlib.suppress(*_CONTROL_RPC_ERRORS, StaleSidecarTurnError):
        await codex_remote.send_interrupt_turn_id(
            SidecarName.normalize(turn.sidecar) is SidecarName.ADMIN,
            thread_id=turn.codex_thread_id,
            turn_id=exc.actual_turn_id,
        )
    await quarantine_thread(turn.codex_thread_id)
    async with SessionLocal() as db:
        await turn_service.finalize_once(
            db,
            turn.id,
            TurnStatus.FAILED,
            error_code=CodexErrorCode.STALE_ACTIVE_TURN,
            error_detail=f"sidecar held {exc.actual_turn_id}",
        )
        await db.commit()


async def _terminal_from_status(turn: TurnRow) -> chat_pb2.ChatEvent | None:
    """Synthesize terminal ChatEvent з `turn.status` для UI close-placeholder.
    На COMPLETED додаємо persisted assistant message прямо у DoneEvent —
    клієнту не треба робити окремий reload щоб дізнатися фінальний row."""
    if turn.status == TurnStatus.COMPLETED:
        done = chat_pb2.DoneEvent(chat_id=turn.chat_id, final_text="")
        if turn.assistant_message_id is not None:
            async with SessionLocal() as db:
                msg = await db.get(Message, turn.assistant_message_id)
            if msg is not None:
                done.message.CopyFrom(message_to_pb(msg))
                done.final_text = msg.text
        return chat_pb2.ChatEvent(done=done)
    if turn.status in (TurnStatus.FAILED, TurnStatus.CANCELLED):
        code = turn.error_code or (
            CodexErrorCode.STREAM_DROPPED if turn.status == TurnStatus.FAILED else "cancelled"
        )
        return error_event(code, turn.error_detail or turn.status.value.lower())
    return None


async def _latest_turn_for_chat(db: AsyncSession, chat_id: int) -> TurnRow | None:
    """Найсвіжіший turn для chat (terminal-replay після reconnect)."""
    row = await db.execute(
        select(Turn).where(Turn.chat_id == chat_id).order_by(Turn.id.desc()).limit(1)
    )
    turn = row.scalar_one_or_none()
    return TurnRow.model_validate(turn) if turn is not None else None


def _review_of(request: chat_pb2.RunTurnRequest) -> ReviewTarget | None:
    if not request.HasField("review"):
        return None
    if request.text.strip() or request.upload_ids:
        raise ConnectError(Code.INVALID_ARGUMENT, "a review takes no text or attachments")
    wanted = request.review
    kind = _REVIEW_KIND_FROM_PB.get(wanted.kind)
    if kind is None:
        raise ConnectError(Code.INVALID_ARGUMENT, "review kind is required")
    return ReviewTarget(
        kind=kind,
        branch=wanted.branch.strip(),
        sha=wanted.sha.strip(),
        instructions=wanted.instructions.strip(),
    )
