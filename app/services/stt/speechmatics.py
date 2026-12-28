"""Speechmatics STT over its realtime WebSocket API.

The recording is decoded to raw samples and streamed as it decodes; the
transcript arrives on the same socket, so nothing waits on a job or asks for
its status. Audio goes only a few chunks ahead of what Speechmatics has
acknowledged, so a long recording never floods its buffer. The multilingual
model needs no language set: it follows Ukrainian, Russian and English as
they come, mixed or not.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from enum import IntEnum, StrEnum
from typing import BinaryIO, Protocol

import orjson
import structlog
import websockets
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.services.stt.base import AudioTranscriptionError
from app.services.stt.decode import (
    ENCODING,
    SAMPLE_RATE,
    AudioDecodeError,
    Decode,
    pcm_chunks,
)

log = structlog.get_logger(__name__)

# Chunks sent but not yet acknowledged; about four seconds of audio.
_IN_FLIGHT_CHUNKS = 16
# The free plan allows two sessions at once; one over that is refused and
# should be tried again after a few seconds.
_BUSY_RETRY_SECONDS = 6.0
_RAW_FORMAT = {"type": "raw", "encoding": ENCODING, "sample_rate": SAMPLE_RATE}


class _Kind(StrEnum):
    AUDIO_ADDED = "AudioAdded"
    ADD_TRANSCRIPT = "AddTranscript"
    END_OF_TRANSCRIPT = "EndOfTranscript"
    WARNING = "Warning"
    ERROR = "Error"


class _BusyClose(IntEnum):
    QUOTA_EXCEEDED = 4005
    JOB_ERROR = 4013


_BUSY_ERRORS = frozenset({"quota_exceeded", "job_error"})


class _Metadata(BaseModel):
    transcript: str = ""


class _Message(BaseModel):
    message: str
    metadata: _Metadata | None = None
    type: str | None = None
    reason: str | None = None


class _Refused(Exception):
    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(f"{kind}: {reason}")
        self.busy = kind in _BUSY_ERRORS


class Socket(Protocol):
    async def send(self, message: str | bytes) -> None: ...

    def __aiter__(self) -> AsyncIterator[str | bytes]: ...


type Connect = Callable[[str, dict[str, str]], AbstractAsyncContextManager[Socket]]


@asynccontextmanager
async def _connect(url: str, headers: dict[str, str]) -> AsyncIterator[Socket]:
    async with websockets.connect(url, additional_headers=headers) as socket:
        yield socket


class SpeechmaticsSTT:
    def __init__(self, connect: Connect = _connect, decode: Decode = pcm_chunks) -> None:
        self._connect = connect
        self._decode = decode
        self._api_key = settings.SPEECHMATICS_API_KEY.strip()
        self._url = settings.SPEECHMATICS_REALTIME_URL
        self._config = {
            "language": settings.SPEECHMATICS_TRANSCRIBE_LANGUAGE,
            "model": settings.SPEECHMATICS_MODEL,
        }

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def transcribe(self, audio: BinaryIO, filename: str) -> str:
        """Returns transcript text; empty when nothing was said."""
        if not self.enabled:
            return ""
        audio.seek(0)
        data = audio.read()
        try:
            async with asyncio.timeout(settings.STT_TIMEOUT_SECONDS):
                text = await self._until_taken(data)
        except _Refused as exc:
            raise AudioTranscriptionError(f"Speechmatics refused the audio: {exc}") from exc
        except AudioDecodeError as exc:
            raise AudioTranscriptionError(f"The recording could not be decoded: {exc}") from exc
        except (websockets.WebSocketException, OSError, ValidationError, TimeoutError) as exc:
            raise AudioTranscriptionError(f"Speechmatics transcription failed: {exc}") from exc
        log.info("speechmatics_transcribed", filename=filename, length=len(text), empty=not text)
        return text

    async def _until_taken(self, data: bytes) -> str:
        """A session over the plan's limit is tried again until the overall timeout."""
        while True:
            try:
                return await self._session(data)
            except _Refused as exc:
                if not exc.busy:
                    raise
            except websockets.ConnectionClosedError as exc:
                if exc.rcvd is None or exc.rcvd.code not in _BusyClose:
                    raise
            log.info("speechmatics_busy_retry")
            await asyncio.sleep(_BUSY_RETRY_SECONDS)

    async def _session(self, data: bytes) -> str:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        async with self._connect(self._url, headers) as socket:
            await socket.send(
                orjson.dumps(
                    {
                        "message": "StartRecognition",
                        "audio_format": _RAW_FORMAT,
                        "transcription_config": self._config,
                    }
                ).decode()
            )
            window = asyncio.Semaphore(_IN_FLIGHT_CHUNKS)
            sender = asyncio.create_task(self._send_audio(socket, data, window))
            try:
                return await _read_transcript(socket, window)
            finally:
                if not sender.done():
                    sender.cancel()
                # A send cut off by the socket breaks the read too, and that is
                # the error told; a recording that would not decode is told as is.
                with contextlib.suppress(
                    asyncio.CancelledError, websockets.WebSocketException, OSError
                ):
                    await sender

    async def _send_audio(self, socket: Socket, data: bytes, window: asyncio.Semaphore) -> None:
        chunks = 0
        async for chunk in self._decode(data):
            await window.acquire()
            await socket.send(chunk)
            chunks += 1
        await socket.send(orjson.dumps({"message": "EndOfStream", "last_seq_no": chunks}).decode())


async def _read_transcript(socket: Socket, window: asyncio.Semaphore) -> str:
    """Final segments come already punctuated; they are joined with a space."""
    segments: list[str] = []
    async for raw in socket:
        message = _Message.model_validate(orjson.loads(raw))
        match message.message:
            case _Kind.AUDIO_ADDED:
                window.release()
            case _Kind.ADD_TRANSCRIPT if message.metadata is not None:
                if segment := message.metadata.transcript.strip():
                    segments.append(segment)
            case _Kind.END_OF_TRANSCRIPT:
                return " ".join(segments)
            case _Kind.ERROR:
                raise _Refused(message.type or "error", message.reason or "")
            case _Kind.WARNING:
                log.warning("speechmatics_warning", kind=message.type, reason=message.reason)
    raise _Refused("closed", "the session ended before the transcript did")
