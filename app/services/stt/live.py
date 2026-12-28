"""Passes a microphone streamed by the browser on to the recogniser and tells
the browser what is heard while the person is still speaking."""

from collections.abc import AsyncIterator, Awaitable, Callable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.services.stt.base import Heard, LiveSession, STTBackend
from app.utils.together import together


class LiveEventKind(StrEnum):
    PARTIAL = "partial"
    FINAL = "final"
    # The whole transcript, once the recording has ended.
    DONE = "done"
    ERROR = "error"


class LiveEvent(BaseModel):
    type: LiveEventKind
    text: str = ""


class LiveControlKind(StrEnum):
    END = "end"


class LiveControl(BaseModel):
    """The browser's one word on the socket besides audio: the recording ended."""

    model_config = ConfigDict(extra="forbid")

    type: LiveControlKind


_EVENT_OF = {Heard.PARTIAL: LiveEventKind.PARTIAL, Heard.FINAL: LiveEventKind.FINAL}

type Tell = Callable[[LiveEvent], Awaitable[None]]


class LiveTranscription:
    def __init__(self, stt: STTBackend) -> None:
        self._stt = stt

    async def relay(self, audio: AsyncIterator[bytes], tell: Tell) -> None:
        """`audio` ends when the browser says the recording has ended."""
        async with self._stt.session(partials=True) as live:
            await together(_pass_on(audio, live), _hear(live, tell))


async def _pass_on(audio: AsyncIterator[bytes], live: LiveSession) -> None:
    async for chunk in audio:
        await live.send(chunk)
    await live.end()


async def _hear(live: LiveSession, tell: Tell) -> None:
    finals: list[str] = []
    async for phrase in live.phrases():
        if phrase.kind is Heard.FINAL and phrase.text:
            finals.append(phrase.text)
        await tell(LiveEvent(type=_EVENT_OF[phrase.kind], text=phrase.text))
    await tell(LiveEvent(type=LiveEventKind.DONE, text=" ".join(finals)))
