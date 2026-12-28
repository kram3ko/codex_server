"""`LiveTranscription`: the browser's audio goes on, and what is heard comes back."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.services.stt.base import Heard, Phrase
from app.services.stt.live import LiveEvent, LiveEventKind, LiveTranscription


class _Session:
    def __init__(self, phrases: list[Phrase]) -> None:
        self._phrases = phrases
        self.audio: list[bytes] = []
        self.ended = False

    async def send(self, chunk: bytes) -> None:
        self.audio.append(chunk)

    async def end(self) -> None:
        self.ended = True

    async def phrases(self) -> AsyncIterator[Phrase]:
        for phrase in self._phrases:
            yield phrase


class _STT:
    enabled = True

    def __init__(self, session: _Session) -> None:
        self.live = session
        self.partials: bool | None = None

    async def transcribe(self, audio, filename: str) -> str:
        raise AssertionError("a live relay transcribes no file")

    @asynccontextmanager
    async def session(self, *, partials: bool) -> AsyncIterator[_Session]:
        self.partials = partials
        yield self.live


async def _microphone() -> AsyncIterator[bytes]:
    yield b"one"
    yield b"two"


async def test_what_is_heard_goes_back_and_ends_with_the_whole_transcript() -> None:
    session = _Session(
        [
            Phrase(Heard.PARTIAL, "при"),
            Phrase(Heard.FINAL, "Привіт,"),
            Phrase(Heard.FINAL, ""),
            Phrase(Heard.FINAL, "how are you?"),
        ]
    )
    stt = _STT(session)
    told: list[LiveEvent] = []

    async def tell(event: LiveEvent) -> None:
        told.append(event)

    await LiveTranscription(stt).relay(_microphone(), tell)

    assert stt.partials is True
    assert session.audio == [b"one", b"two"] and session.ended
    assert [(event.type, event.text) for event in told] == [
        (LiveEventKind.PARTIAL, "при"),
        (LiveEventKind.FINAL, "Привіт,"),
        (LiveEventKind.FINAL, ""),
        (LiveEventKind.FINAL, "how are you?"),
        (LiveEventKind.DONE, "Привіт, how are you?"),
    ]
