"""Pipeline що проганяє Codex-стрім у protobuf ChatEvent для web RPC.

Інкапсулює: idle-timeout, error/cancel-paths, fan-out у event_bus,
персистенс final/partial assistant message + emit подій у журнал.
"""

import asyncio
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass, field
from typing import Any

import structlog

from app.config import settings
from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.models import EventKind, Message, MessageRole, Turn, TurnStatus
from app.services.bus.default import event_bus
from app.services.codex import codex_remote
from app.services.codex.client import CodexClient, StaleTurnStreamError
from app.services.codex.collector import StreamCollector
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.events import (
    Attachment,
    DoneEvent,
    ErrorEvent,
    NoticeRecord,
    ReasoningEvent,
    TokenEvent,
    ToolCallRecord,
)
from app.services.codex.review import ReviewTarget
from app.services.codex.runner import quarantine_thread
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage import poller as usage_poller
from app.services.events.default import event_service
from app.services.messages.default import message_service
from app.services.protobuf import message_to_pb
from app.services.tts.attach import attach_tts_to_message
from app.services.tts.default import speech_stream, tts_service
from app.services.tts.encode import encode_pcm
from app.services.tts.live import LiveSpeech
from app.services.turns.coalesce import DeltaCoalescer, DeltaKind
from app.services.turns.default import turn_service
from app.services.turns.frames import (
    chat_event_to_pb,
    error_event,
    final_text_for_done_frame,
)
from app.services.turns.probe import (
    CodexTurnTerminal,
    interrupt_best_effort,
    probe_or_extend_idle,
)
from app.services.turns.result import persist_result
from app.services.turns.schemas import TurnResult
from app.services.uploads.default import upload_service

log = structlog.get_logger(__name__)

_DELTA_KINDS: dict[type, DeltaKind] = {
    TokenEvent: DeltaKind.TOKEN,
    ReasoningEvent: DeltaKind.REASONING,
}

# Strong refs до fire-and-forget background tasks (TTS attach після final
# yield). Без цього GC може зібрати task посеред synth.
_BG_TASKS: set[asyncio.Task[None]] = set()


@dataclass
class _StreamState:
    """Steer-boundary segmentation state. Partial rows — transient live
    snapshots (тільки для streaming chronology); на successful done
    видаляються, лишається single final assistant row як source of truth.
    На error/cancel/timeout — partial-rows зберігаються як "що встигло
    прийти до обриву" (`persist_visible_partial`).
    """

    collector: StreamCollector
    turn_id: int | None = None
    events_count: int = 0
    last_event_type: str = "none"
    segment_buffer_offset: int = 0
    segment_tool_count: int = 0
    seen_steer_count: int = 0
    partial_msg_ids: list[int] = field(default_factory=list)

    def cut_segment(self) -> None:
        self.segment_buffer_offset = len(self.collector.buffer)
        self.segment_tool_count = len(self.collector.tool_calls)


async def stream_turn(
    client: CodexClient,
    text: str,
    persisted_chat_id: int,
    user_pk: int,
    *,
    image_urls: tuple[str, ...] = (),
    voice_reply: bool = False,
    client_id: str | None = None,
    turn_id: int | None = None,
    sidecar: SidecarName | None = None,
    review: ReviewTarget | None = None,
) -> AsyncIterator[chat_pb2.ChatEvent]:
    """Runs one turn; a voice reply is spoken live while its text streams."""
    live = (
        LiveSpeech(tts_service, encode_pcm, speech_stream, turn_id)
        if voice_reply and tts_service.enabled and turn_id is not None
        else None
    )
    try:
        async for event in _stream_turn(
            client,
            text,
            persisted_chat_id,
            user_pk,
            image_urls=image_urls,
            voice_reply=voice_reply,
            client_id=client_id,
            turn_id=turn_id,
            sidecar=sidecar,
            review=review,
            live=live,
        ):
            yield event
    finally:
        if live is not None:
            _in_background(live.abort())


def _in_background(work: Coroutine[Any, Any, None]) -> None:
    # Held in a module-level set so the task is not collected midway.
    task = asyncio.create_task(work)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)


async def _stream_turn(
    client: CodexClient,
    text: str,
    persisted_chat_id: int,
    user_pk: int,
    *,
    image_urls: tuple[str, ...] = (),
    voice_reply: bool = False,
    client_id: str | None = None,
    turn_id: int | None = None,
    sidecar: SidecarName | None = None,
    review: ReviewTarget | None = None,
    live: LiveSpeech | None = None,
) -> AsyncIterator[chat_pb2.ChatEvent]:
    state = _StreamState(collector=StreamCollector(), turn_id=turn_id)

    async def _on_started(codex_turn_id: str, thread_id: str) -> None:
        await _mark_started(turn_id, thread_id, codex_turn_id)

    async def _on_idle() -> bool:
        return await _handle_idle(
            client,
            persisted_chat_id=persisted_chat_id,
            turn_id=turn_id,
            events_count=state.events_count,
            last_event_type=state.last_event_type,
        )

    async def _check_steer_boundary() -> None:
        if turn_id is None:
            return
        cur = await codex_remote.peek_steer_count(turn_id)
        if cur <= state.seen_steer_count:
            return
        state.seen_steer_count = cur
        await _persist_segment(state, persisted_chat_id, user_pk)

    async def _on_rate_limits_update(snapshot: dict[str, Any]) -> None:
        if sidecar is not None:
            await usage_poller.publish_rate_limits(sidecar, snapshot)

    stream = client.run_turn(
        text,
        attachments=image_urls,
        on_started=_on_started,
        idle_s=settings.WEB_TURN_TIMEOUT_SECONDS,
        on_idle=_on_idle,
        on_rate_limits_update=_on_rate_limits_update,
        review=review,
    )

    # Deltas of one kind (text, reasoning) travel together up
    # to CHAT_TOKEN_COALESCE_BYTES; any other event sends what is held first.
    # event_bus.publish + collector.absorb still see every event on its own.
    coalescer = DeltaCoalescer(settings.CHAT_TOKEN_COALESCE_BYTES)

    try:
        async for ev in stream:
            state.events_count += 1
            state.last_event_type = type(ev).__name__
            await event_bus.publish(persisted_chat_id, ev)
            state.collector.absorb(ev)
            match ev:
                case ErrorEvent():
                    flushed = coalescer.flush()
                    if flushed is not None:
                        yield flushed
                    yield chat_event_to_pb(ev, user_pk)
                    await _emit_event(
                        persisted_chat_id,
                        user_pk,
                        EventKind.TURN_FAILED,
                        {"code": ev.code, "detail": ev.detail},
                    )
                    return
                case DoneEvent():
                    flushed = coalescer.flush()
                    if flushed is not None:
                        yield flushed
                    # Якщо steer прилетів між останнім boundary-check і done
                    # (нема ані non-Token event, ані coalesce-flush) —
                    # pre-steer контент попав би у final одним blob. Flush
                    # тут гарантує pre/post steer rows розділені.
                    await _check_steer_boundary()
                    break
                case TokenEvent(delta=delta) | ReasoningEvent(delta=delta):
                    if live is not None and isinstance(ev, TokenEvent):
                        live.feed(delta)
                    ready = coalescer.add(_DELTA_KINDS[type(ev)], delta)
                    for event in ready:
                        yield event
                    # Steer-boundary check на flush — амортизовано рідко
                    # (раз на ~CHAT_TOKEN_COALESCE_BYTES), не на кожен delta.
                    if ready:
                        await _check_steer_boundary()
                case _:
                    flushed = coalescer.flush()
                    if flushed is not None:
                        yield flushed
                    yield chat_event_to_pb(ev, user_pk)
                    # Non-Token події рідкі (tool calls, attachments) — check без
                    # амортизації, latency Redis GET ~0.5ms прийнятна.
                    await _check_steer_boundary()
    except CodexTurnTerminal as exc:
        event = await _event_from_probe_terminal(
            state,
            persisted_chat_id,
            user_pk,
            status=exc.status,
            raw_status=exc.detail or exc.status.value,
            client_id=client_id,
            turn_id=turn_id,
        )
        yield event
        return
    except StaleTurnStreamError as exc:
        await interrupt_best_effort(client, reason="web_stale_turn_stream")
        await quarantine_thread(client.current_thread_id)
        await _persist_visible_partial(state, persisted_chat_id, user_pk, client_id=client_id)
        detail = "stale-turn-notifications"
        yield error_event(CodexErrorCode.TURN_TIMEOUT, detail)
        await _emit_event(
            persisted_chat_id,
            user_pk,
            EventKind.THREAD_RESET,
            {"reason": "stale_turn_stream", "diagnostics": exc.diagnostics},
        )
        return
    except TimeoutError:
        # Idle-timeout — best-effort interrupt sidecar + quarantine thread,
        # інакше наступний run_turn пробує resume тої самої мертвої thread.
        diagnostics = client.turn_diagnostics()
        await interrupt_best_effort(client, reason="web_idle_timeout")
        await quarantine_thread(client.current_thread_id)
        await _persist_visible_partial(state, persisted_chat_id, user_pk, client_id=client_id)
        detail = f"idle>{settings.WEB_TURN_TIMEOUT_SECONDS}s"
        yield error_event(CodexErrorCode.TURN_TIMEOUT, detail)
        await _emit_event(
            persisted_chat_id,
            user_pk,
            EventKind.TURN_FAILED,
            {"code": CodexErrorCode.TURN_TIMEOUT, "detail": detail, "diagnostics": diagnostics},
        )
        return
    except asyncio.CancelledError:
        await interrupt_best_effort(client, reason="web_cancelled")
        await _persist_visible_partial(state, persisted_chat_id, user_pk, client_id=client_id)
        await _emit_event(
            persisted_chat_id,
            user_pk,
            EventKind.TURN_INTERRUPTED,
            {"source": "web", "partial_len": len(state.collector.buffer)},
        )
        raise
    except Exception as exc:
        log.exception("web_rpc_codex_run_turn_failed")
        yield error_event(CodexErrorCode.CODEX_ERROR, str(exc))
        await _emit_event(
            persisted_chat_id,
            user_pk,
            EventKind.TURN_FAILED,
            {"exc_type": type(exc).__name__},
        )
        return

    if not state.collector.done_seen:
        yield error_event(CodexErrorCode.STREAM_DROPPED, "Codex stream ended without completion")
        await _emit_event(
            persisted_chat_id,
            user_pk,
            EventKind.TURN_FAILED,
            {"reason": CodexErrorCode.STREAM_DROPPED},
        )
        return

    # Final-of-turn persist: single atomic transaction (INSERT final + attach
    # до turn + DELETE partials + TURN_COMPLETED emit). На crash будь-якого
    # кроку все rollback-иться — БД лишається consistent.
    final_text = state.collector.final_text or state.collector.buffer
    partials_count = len(state.partial_msg_ids)
    assistant_msg = await _finalize_turn_persist(
        persisted_chat_id,
        user_pk,
        final_text,
        list(state.collector.tool_calls),
        list(state.collector.attachments),
        notices=list(state.collector.notices),
        client_id=client_id,
        turn_id=turn_id,
        partial_msg_ids=state.partial_msg_ids,
    )
    state.partial_msg_ids.clear()
    if assistant_msg is None:
        yield await _superseded_terminal_event(persisted_chat_id, turn_id)
        return

    # The voice file is made off the hot path: the turn is done for its
    # clients first, and the audio is attached when ready.
    if voice_reply and state.collector.final_text.strip():
        if live is not None:
            live.hand_over()
        _in_background(
            attach_tts_to_message(
                assistant_msg.id, state.collector.final_text, persisted_chat_id, user_pk, live
            )
        )

    # Anomaly-only: empty final з partials або final коротший за buffer
    # (codex-reformat дав менше тексту ніж стримилось — раніше було data-loss).
    # Норма — silent; немає метричного pipeline у цьому setup-і щоб лити info.
    final_len = len(state.collector.final_text)
    buffer_len = len(state.collector.buffer)
    if (final_len == 0 and partials_count > 0) or buffer_len > final_len:
        log.warning(
            "web_done_anomaly",
            turn_id=turn_id,
            client_id=client_id,
            assistant_msg_id=assistant_msg.id,
            final_text_len=final_len,
            buffer_len=buffer_len,
            partials_deleted=partials_count,
        )
    yield chat_pb2.ChatEvent(
        done=chat_pb2.DoneEvent(
            chat_id=persisted_chat_id,
            final_text=final_text_for_done_frame(
                state.collector.final_text,
                state.collector.buffer,
            ),
            message=message_to_pb(assistant_msg),
        )
    )


async def _mark_started(
    turn_id: int | None,
    thread_id: str,
    codex_turn_id: str,
) -> None:
    if turn_id is None:
        return
    async with SessionLocal() as db:
        await turn_service.mark_running(db, turn_id, thread_id, codex_turn_id)
        await db.commit()


async def _handle_idle(
    client: CodexClient,
    *,
    persisted_chat_id: int,
    turn_id: int | None,
    events_count: int,
    last_event_type: str,
) -> bool:
    if await codex_remote.consume_steer(persisted_chat_id, client.current_turn_id):
        return client.extend_idle_deadline()
    if turn_id is not None and await probe_or_extend_idle(client, turn_id):
        return client.extend_idle_deadline()

    diagnostics = client.turn_diagnostics()
    log.error(
        "web_rpc_codex_idle_timeout",
        db_chat_id=persisted_chat_id,
        idle_timeout_s=settings.WEB_TURN_TIMEOUT_SECONDS,
        events_count=events_count,
        last_event_type=last_event_type,
        **diagnostics,
    )
    await interrupt_best_effort(client, reason="web_idle_timeout")
    return False


async def _event_from_probe_terminal(
    state: _StreamState,
    persisted_chat_id: int,
    user_pk: int,
    *,
    status: TurnStatus,
    raw_status: str,
    client_id: str | None,
    turn_id: int | None,
) -> chat_pb2.ChatEvent:
    if status == TurnStatus.COMPLETED:
        # Same архітектура що й normal-done path: INSERT final + bind + DELETE
        # partials. Skip persist на абсолютно пустий результат — нема що
        # commit-ити; partial-rows вже видалені у попередніх sweep-ах не
        # будуть, бо їх теж нема.
        full_text = state.collector.final_text or state.collector.buffer
        message = None
        has_content = bool(full_text or state.collector.tool_calls or state.collector.attachments)
        if has_content:
            message = await _finalize_turn_persist(
                persisted_chat_id,
                user_pk,
                full_text,
                list(state.collector.tool_calls),
                list(state.collector.attachments),
                notices=list(state.collector.notices),
                client_id=client_id,
                turn_id=turn_id,
                partial_msg_ids=state.partial_msg_ids,
            )
            state.partial_msg_ids.clear()
            if message is None:
                return await _superseded_terminal_event(persisted_chat_id, turn_id)
        done = chat_pb2.DoneEvent(
            chat_id=persisted_chat_id,
            final_text=final_text_for_done_frame(full_text, state.collector.buffer),
        )
        if message is not None:
            done.message.CopyFrom(message_to_pb(message))
        return chat_pb2.ChatEvent(done=done)

    await _persist_visible_partial(state, persisted_chat_id, user_pk, client_id=client_id)
    return error_event(f"codex_reported_{raw_status}", raw_status)


async def _persist_visible_partial(
    state: _StreamState,
    persisted_chat_id: int,
    user_pk: int,
    *,
    client_id: str | None,
) -> None:
    """Error/cancel/timeout path: INSERT delta-segment з прапором partial=true.
    Partial-rows цього turn-у НЕ видаляються (Variant A: на successful done
    final overrides все, але на abort partial-rows є snapshot обриву —
    єдина наявна інформація). Якщо delta пуста — нема що зберігати."""
    text_delta, tools_delta = _segment_delta(state)
    if not (text_delta or tools_delta):
        return
    msg = await _persist_assistant_turn(
        persisted_chat_id,
        user_pk,
        text_delta,
        tools_delta,
        [],  # attachments persist-яться на final; abort → губимо їх (acceptable)
        partial=True,
        client_id=client_id,
        turn_id=state.turn_id,
    )
    if msg is not None:
        state.partial_msg_ids.append(msg.id)
    state.cut_segment()


async def _persist_segment(
    state: _StreamState,
    persisted_chat_id: int,
    user_pk: int,
) -> None:
    """Steer-boundary partial snapshot: live chronology підказка під час
    streaming. На successful done усі partial-rows цього turn-у видаляються
    у `_finalize_turn_persist` (final assistant row є source of truth).
    Tools-only boundary (text_delta пустий) пропускаємо — інакше UI рендерить
    empty-text partial як false-positive 'Codex was thinking — interrupted'."""
    text_delta, tools_delta = _segment_delta(state)
    if not text_delta:
        return
    msg = await _persist_assistant_turn(
        persisted_chat_id,
        user_pk,
        text_delta,
        tools_delta,
        [],  # attachments persist-яться тільки на final у одному row
        partial=True,
        client_id=None,
        emit_journal=False,
        turn_id=state.turn_id,
    )
    if msg is not None:
        state.partial_msg_ids.append(msg.id)
    state.cut_segment()


def _segment_delta(
    state: _StreamState,
) -> tuple[str, list[ToolCallRecord]]:
    """Delta text+tools з останнього `cut_segment` — лише для PARTIAL
    snapshot-ів. Final-path не використовує (там повний INSERT + DELETE
    partials атомарно у `_finalize_turn_persist`)."""
    text_delta = state.collector.buffer[state.segment_buffer_offset :]
    tools_delta = list(state.collector.tool_calls[state.segment_tool_count :])
    return text_delta, tools_delta


async def _finalize_turn_persist(
    persisted_chat_id: int,
    user_pk: int,
    text: str,
    tool_calls: list[ToolCallRecord],
    tool_attachments: list[Attachment],
    *,
    notices: list[NoticeRecord],
    client_id: str | None,
    turn_id: int | None,
    partial_msg_ids: list[int],
) -> Message | None:
    """All-or-nothing final-of-turn persist: INSERT final assistant + attach
    до turn + DELETE transient partials + emit TURN_COMPLETED — все у одній
    транзакції. Якщо DELETE впаде, final/attach теж rollback (інакше БД
    залишилася б з final+partial duplicates або orphan attach).
    None — turn уже terminal без assistant row (recovery закрив його)."""
    async with SessionLocal() as db:
        turn = await db.get(Turn, turn_id, with_for_update=True) if turn_id is not None else None
        assistant_msg = await persist_result(
            db,
            TurnResult(
                text=text,
                tool_calls=tool_calls,
                attachments=tool_attachments,
                notices=notices,
                client_id=client_id,
            ),
            chat_id=persisted_chat_id,
            user_id=user_pk,
            turn=turn,
            partial_msg_ids=partial_msg_ids,
        )
        if assistant_msg is None:
            return None
        await db.commit()
        await db.refresh(assistant_msg)
        return assistant_msg


async def _superseded_terminal_event(
    persisted_chat_id: int,
    turn_id: int | None,
) -> chat_pb2.ChatEvent:
    """Late worker reached its terminal step after recovery finalized the turn:
    report the state the DB already holds instead of a crash."""
    async with SessionLocal() as db:
        turn = await db.get(Turn, turn_id) if turn_id is not None else None
    if turn is None or turn.status == TurnStatus.COMPLETED:
        return chat_pb2.ChatEvent(done=chat_pb2.DoneEvent(chat_id=persisted_chat_id, final_text=""))
    return error_event(
        turn.error_code or CodexErrorCode.CODEX_ERROR,
        turn.error_detail or "turn finalized by recovery",
    )


async def _persist_assistant_turn(
    persisted_chat_id: int,
    user_pk: int,
    text: str,
    tool_calls: list[ToolCallRecord],
    tool_attachments: list[Attachment],
    *,
    partial: bool = False,
    client_id: str | None = None,
    emit_journal: bool = True,
    turn_id: int | None = None,
) -> Message | None:
    """INSERT новий assistant row + (опційно) emit journal event.
    None — turn уже terminal (recovery закрив його раніше за worker), partial
    пропускається, інакше він лишився б поруч із консолідованою відповіддю.

    `partial=True` → `meta.partial=true` → UI рендерить badge
    "interrupted/streaming". На final partial-flag НЕ ставимо.
    `client_id` — anchor для live streaming placeholder swap у Chat.svelte;
    пишеться тільки коли `not partial` (partial-rows ключуються по
    autoincrement id, інакше дубль ключа у Svelte keyed `{#each}` крашить
    компонент).
    `emit_journal=False` → пропустити TURN_COMPLETED/TURN_FAILED event у
    журналі (для partial-сегментів — final сам емітить термінальну подію).
    """
    async with SessionLocal() as db:
        if turn_id is not None:
            turn = await db.get(Turn, turn_id, with_for_update=True)
            if turn is not None and turn.status not in (TurnStatus.STARTING, TurnStatus.RUNNING):
                log.info("partial_skipped_turn_terminal", turn_id=turn_id, status=turn.status)
                return None
        uploads = await upload_service.attachment_meta(
            db,
            chat_id=persisted_chat_id,
            user_id=user_pk,
            attachments=tool_attachments,
        )
        meta: dict[str, Any] = {}
        if partial:
            meta["partial"] = True
        if turn_id is not None:
            meta["turn_id"] = turn_id
        if tool_calls:
            meta["calls"] = tool_calls
        meta.update(uploads)
        if client_id and not partial:
            meta["client_id"] = client_id
        assistant_msg = await message_service.append(
            db,
            persisted_chat_id,
            MessageRole.ASSISTANT,
            text,
            meta=meta or None,
        )
        payload: dict[str, Any] = {
            "final_text_len": len(text),
            "tool_calls": len(tool_calls),
            "uploads": sum(map(len, uploads.values())),
        }
        if partial:
            payload["reason"] = CodexErrorCode.STREAM_DROPPED
        if emit_journal:
            await event_service.emit(
                db,
                EventKind.TURN_FAILED if partial else EventKind.TURN_COMPLETED,
                chat_id=persisted_chat_id,
                user_id=user_pk,
                payload=payload,
            )
        await db.commit()
        await db.refresh(assistant_msg)
        return assistant_msg


async def _emit_event(
    chat_id: int,
    user_pk: int,
    kind: EventKind,
    payload: dict[str, Any] | None = None,
) -> None:
    async with SessionLocal() as session:
        await event_service.emit(
            session,
            kind,
            chat_id=chat_id,
            user_id=user_pk,
            payload=payload,
        )
        await session.commit()
