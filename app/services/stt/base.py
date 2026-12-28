"""STT backend contract — all speech-to-text providers implement this Protocol."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import BinaryIO, Protocol

# Every recogniser here takes audio as this: mono, 16-bit little-endian.
PCM_SAMPLE_RATE = 16_000
PCM_ENCODING = "pcm_s16le"


class AudioTranscriptionError(RuntimeError):
    pass


class Heard(StrEnum):
    # Words still being decided; the next partial replaces this one.
    PARTIAL = "partial"
    FINAL = "final"


@dataclass(frozen=True, slots=True)
class Phrase:
    kind: Heard
    text: str


class LiveSession(Protocol):
    """Raw 16 kHz mono 16-bit samples in, phrases out as they are heard."""

    async def send(self, chunk: bytes) -> None: ...

    async def end(self) -> None: ...

    def phrases(self) -> AsyncIterator[Phrase]: ...


class STTBackend(Protocol):
    @property
    def enabled(self) -> bool: ...

    async def transcribe(self, audio: BinaryIO, filename: str) -> str: ...

    def session(self, *, partials: bool) -> AbstractAsyncContextManager[LiveSession]: ...


class NullSTT:
    """Fallback when no STT credentials are configured. Returns empty silently."""

    enabled: bool = False

    async def transcribe(self, audio: BinaryIO, filename: str) -> str:
        return ""

    def session(self, *, partials: bool) -> AbstractAsyncContextManager[LiveSession]:
        raise AudioTranscriptionError("speech-to-text is not configured")
