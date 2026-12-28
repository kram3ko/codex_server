"""The panel's microphone, streamed for transcription while it records.

Audio comes as binary frames of raw 16 kHz mono 16-bit samples; the one text
frame is `{"type": "end"}`. What is heard goes back as JSON `LiveEvent`s and
the socket closes after `done` or `error`. The session cookie signs it in;
the origin must be the panel's own, as a browser sends that cookie anywhere.
"""

import asyncio
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import structlog
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError

from app.api.session import signed_in_user
from app.config import settings
from app.services.stt.base import AudioTranscriptionError
from app.services.stt.default import live_transcription
from app.services.stt.live import LiveControl, LiveEvent, LiveEventKind
from app.services.stt.speechmatics import SOCKET_ERRORS

log = structlog.get_logger(__name__)

router = APIRouter()


@router.websocket("/api/voice/transcribe")
async def transcribe(socket: WebSocket) -> None:
    if not _same_origin(socket):
        await socket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        user = await signed_in_user(socket)
    except HTTPException:
        await socket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await socket.accept()
    try:
        async with asyncio.timeout(settings.STT_LIVE_MAX_SECONDS):
            await live_transcription.relay(
                _audio(socket), lambda event: socket.send_text(event.model_dump_json())
            )
    except WebSocketDisconnect:
        return
    except (AudioTranscriptionError, ValidationError, TimeoutError, *SOCKET_ERRORS) as exc:
        log.warning("live_transcription_failed", user_id=user.id, error=str(exc))
        await socket.send_text(
            LiveEvent(type=LiveEventKind.ERROR, text="Transcription failed").model_dump_json()
        )
    await socket.close()


def _same_origin(socket: WebSocket) -> bool:
    origin = socket.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc == socket.headers.get("host")


async def _audio(socket: WebSocket) -> AsyncIterator[bytes]:
    while True:
        message = await socket.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", status.WS_1000_NORMAL_CLOSURE))
        if (chunk := message.get("bytes")) is not None:
            yield chunk
        elif (text := message.get("text")) is not None:
            LiveControl.model_validate_json(text)
            return
