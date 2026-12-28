"""Speechmatics STT over its realtime WebSocket API.

One session type serves both sources: a recording decoded to raw samples as
it streams (Telegram voice notes), and a microphone the browser streams live.
The transcript arrives on the same socket, so nothing waits on a job or asks
for its status. Audio goes only a few chunks ahead of what Speechmatics has
acknowledged, so a long recording never floods its buffer. The multilingual
model needs no language set: it follows Ukrainian, Russian and English as
they come, mixed or not.
"""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from enum import IntEnum, StrEnum
from typing import BinaryIO, Protocol

import orjson
import structlog
import websockets
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.services.stt.base import (
    PCM_ENCODING,
    PCM_SAMPLE_RATE,
    AudioTranscriptionError,
    Heard,
    Phrase,
)
from app.services.stt.decode import AudioDecodeError, Decode, pcm_chunks
from app.utils.together import together

log = structlog.get_logger(__name__)

# Chunks sent but not yet acknowledged; a few seconds of audio.
_IN_FLIGHT_CHUNKS = 16
# The free plan allows two sessions at once; one over that is refused and
# should be tried again after a few seconds.
_BUSY_RETRY_SECONDS = 6.0
_RAW_FORMAT = {"type": "raw", "encoding": PCM_ENCODING, "sample_rate": PCM_SAMPLE_RATE}
SOCKET_ERRORS = (websockets.WebSocketException, OSError, ValidationError)


class _Kind(StrEnum):
    RECOGNITION_STARTED = "RecognitionStarted"
    AUDIO_ADDED = "AudioAdded"
    ADD_PARTIAL_TRANSCRIPT = "AddPartialTranscript"
    ADD_TRANSCRIPT = "AddTranscript"
    END_OF_TRANSCRIPT = "EndOfTranscript"
    WARNING = "Warning"
    ERROR = "Error"


class _BusyClose(IntEnum):
    QUOTA_EXCEEDED = 4005
    JOB_ERROR = 4013


_BUSY_ERRORS = frozenset({"quota_exceeded", "job_error"})
_HEARD: dict[str, Heard] = {
    _Kind.ADD_PARTIAL_TRANSCRIPT: Heard.PARTIAL,
    _Kind.ADD_TRANSCRIPT: Heard.FINAL,
}


class _Metadata(BaseModel):
    transcript: str = ""


class _Message(BaseModel):
    message: str
    metadata: _Metadata | None = None
    type: str | None = None
    reason: str | None = None


class Refused(AudioTranscriptionError):
    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(f"Speechmatics refused: {kind}: {reason}")
        self.busy = kind in _BUSY_ERRORS


class Socket(Protocol):
    async def send(self, message: str | bytes) -> None: ...

    async def recv(self) -> str | bytes: ...


type Connect = Callable[[str, dict[str, str]], AbstractAsyncContextManager[Socket]]


@asynccontextmanager
async def _connect(url: str, headers: dict[str, str]) -> AsyncIterator[Socket]:
    async with websockets.connect(url, additional_headers=headers) as socket:
        yield socket


async def _receive(socket: Socket) -> _Message:
    try:
        raw = await socket.recv()
    except websockets.ConnectionClosedOK as exc:
        raise Refused("closed", "the session ended before the transcript did") from exc
    message = _Message.model_validate(orjson.loads(raw))
    if message.message == _Kind.ERROR:
        raise Refused(message.type or "error", message.reason or "")
    if message.message == _Kind.WARNING:
        log.warning("speechmatics_warning", kind=message.type, reason=message.reason)
    return message


class RealtimeSession:
    def __init__(self, socket: Socket) -> None:
        self._socket = socket
        self._window = asyncio.Semaphore(_IN_FLIGHT_CHUNKS)
        self._sent = 0

    async def send(self, chunk: bytes) -> None:
        await self._window.acquire()
        await self._socket.send(chunk)
        self._sent += 1

    async def end(self) -> None:
        await self._socket.send(
            orjson.dumps({"message": "EndOfStream", "last_seq_no": self._sent}).decode()
        )

    async def phrases(self) -> AsyncIterator[Phrase]:
        """What is heard, until the transcript ends; acknowledgements open the window."""
        while True:
            message = await _receive(self._socket)
            if message.message == _Kind.AUDIO_ADDED:
                self._window.release()
            elif message.message == _Kind.END_OF_TRANSCRIPT:
                return
            elif (kind := _HEARD.get(message.message)) and message.metadata:
                yield Phrase(kind, message.metadata.transcript.strip())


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
        finals: list[str] = []
        try:
            async with asyncio.timeout(settings.STT_TIMEOUT_SECONDS):
                async with self.session(partials=False) as live:
                    await together(self._feed(live, data), _collect(live, finals))
        except AudioDecodeError as exc:
            raise AudioTranscriptionError(f"The recording could not be decoded: {exc}") from exc
        except (*SOCKET_ERRORS, TimeoutError) as exc:
            raise AudioTranscriptionError(f"Speechmatics transcription failed: {exc}") from exc
        text = " ".join(part for part in finals if part)
        log.info("speechmatics_transcribed", filename=filename, length=len(text), empty=not text)
        return text

    @asynccontextmanager
    async def session(self, *, partials: bool) -> AsyncIterator[RealtimeSession]:
        """A started recognition; one over the plan's limit is tried again."""
        async with AsyncExitStack() as stack:
            socket = await self._started(stack, partials)
            yield RealtimeSession(socket)

    async def _started(self, stack: AsyncExitStack, partials: bool) -> Socket:
        start = orjson.dumps(
            {
                "message": "StartRecognition",
                "audio_format": _RAW_FORMAT,
                "transcription_config": {**self._config, "enable_partials": partials},
            }
        ).decode()
        headers = {"Authorization": f"Bearer {self._api_key}"}
        while True:
            attempt = AsyncExitStack()
            try:
                socket = await attempt.enter_async_context(self._connect(self._url, headers))
                await socket.send(start)
                while (await _receive(socket)).message != _Kind.RECOGNITION_STARTED:
                    pass
            except Refused as exc:
                await attempt.aclose()
                if not exc.busy:
                    raise
            except websockets.ConnectionClosedError as exc:
                await attempt.aclose()
                if exc.rcvd is None or exc.rcvd.code not in _BusyClose:
                    raise
            except BaseException:
                await attempt.aclose()
                raise
            else:
                stack.push_async_exit(attempt)
                return socket
            log.info("speechmatics_busy_retry")
            await asyncio.sleep(_BUSY_RETRY_SECONDS)

    async def _feed(self, live: RealtimeSession, data: bytes) -> None:
        async for chunk in self._decode(data):
            await live.send(chunk)
        await live.end()


async def _collect(live: RealtimeSession, finals: list[str]) -> None:
    async for phrase in live.phrases():
        if phrase.kind is Heard.FINAL:
            finals.append(phrase.text)
