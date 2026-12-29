"""A voice reply spoken while its text is still being written.

The text is cut at finished paragraphs, never inside a code block. Each
paragraph is spoken in parts side by side, and the parts go out in order on
the turn's speech stream as small MP3 files that a browser plays one after
another. The same samples, joined, become the reply's voice file, so the
words are synthesized once. A part that fails is skipped live and makes the
file be spoken anew from the final text.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import cast

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import settings
from app.services.tts.base import AudioEncoding, SpeechSynthesisError, TTSBackend
from app.services.tts.lang import detect_language_code
from app.services.tts.speech_text import speech_parts

_PARAGRAPH = "\n\n"
_FENCE = "```"
_PARTS_AT_ONCE = 4
_AUDIO_FIELD = "audio"
_END_FIELD = "end"
# A listener that finds no speech this long after asking gives up: the
# reply was not spoken, or its stream is gone.
_LISTEN_START_S = 60.0

type Encode = Callable[[bytes, int, AudioEncoding], Awaitable[bytes]]
type _StreamBatches = list[tuple[bytes, list[tuple[bytes, dict[bytes, bytes]]]]]

log = structlog.get_logger(__name__)


class SpeechStream:
    """The spoken parts of one turn's reply, in order, then an end mark."""

    def __init__(self, redis: Callable[[], Redis]) -> None:
        self._redis = redis

    @staticmethod
    def _key(turn_id: int) -> str:
        return f"turn:{turn_id}:speech"

    async def publish(self, turn_id: int, audio: bytes) -> None:
        await self._add(turn_id, _AUDIO_FIELD, audio)

    async def end(self, turn_id: int) -> None:
        await self._add(turn_id, _END_FIELD, b"1")

    async def listen(self, turn_id: int) -> AsyncIterator[bytes]:
        """Every part from the first, as it comes, until the end mark."""
        cursor = b"0"
        loop = asyncio.get_running_loop()
        started = loop.time()
        heard = False
        while True:
            response = await self._redis().xread(
                {self._key(turn_id): cursor}, block=settings.TURN_STREAM_TAIL_BLOCK_MS, count=16
            )
            if not response:
                if not heard and loop.time() - started > _LISTEN_START_S:
                    return
                continue
            heard = True
            for _stream, entries in cast("_StreamBatches", response):
                for entry_id, fields in entries:
                    cursor = entry_id
                    if _END_FIELD.encode() in fields:
                        return
                    yield fields[_AUDIO_FIELD.encode()]

    async def _add(self, turn_id: int, field: str, value: bytes) -> None:
        key = self._key(turn_id)
        await self._redis().xadd(key, {field: value})
        await self._redis().expire(key, settings.TURN_STREAM_TTL_S)


class LiveSpeech:
    """One reply's speech; fed the text as it streams, finished with the final text."""

    def __init__(self, tts: TTSBackend, encode: Encode, stream: SpeechStream, turn_id: int) -> None:
        self._tts = tts
        self._encode = encode
        self._stream = stream
        self._turn_id = turn_id
        self._fed = ""
        self._cut = 0
        self._language: str | None = None
        self._gate = asyncio.Semaphore(_PARTS_AT_ONCE)
        self._spoken: asyncio.Queue[asyncio.Task[bytes] | None] = asyncio.Queue()
        self._publisher: asyncio.Task[None] | None = None
        self._samples: list[bytes] = []
        self._missed = False
        self._handed_over = False

    def feed(self, delta: str) -> None:
        self._fed += delta
        if "\n" not in delta:
            return
        end = self._last_break()
        if end is None:
            return
        block = self._fed[self._cut : end]
        self._cut = end + len(_PARAGRAPH)
        self._say(block)

    def hand_over(self) -> None:
        """The reply's voice file will be made by `finish`; `abort` leaves it be."""
        self._handed_over = True

    async def finish(self, final_text: str) -> bytes | None:
        """Speaks the rest; the reply's samples, or None if they do not match the text."""
        if final_text.startswith(self._fed):
            self._say(final_text[self._cut :])
        else:
            self._missed = True
        await self._spoken.put(None)
        if self._publisher is not None:
            await self._publisher
        await self._end()
        if self._missed or not self._samples:
            return None
        return b"".join(self._samples)

    async def abort(self) -> None:
        """The turn ended without a reply to speak."""
        if self._handed_over:
            return
        if self._publisher is not None:
            self._publisher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._publisher
        while not self._spoken.empty():
            part = self._spoken.get_nowait()
            if part is not None:
                part.cancel()
        await self._end()

    def _last_break(self) -> int | None:
        """The last paragraph break not inside a code block, past what is said."""
        found: int | None = None
        at = self._fed.find(_PARAGRAPH, self._cut)
        while at >= 0:
            if self._fed.count(_FENCE, 0, at) % 2 == 0:
                found = at
            at = self._fed.find(_PARAGRAPH, at + len(_PARAGRAPH))
        return found

    def _say(self, block: str) -> None:
        for part in speech_parts(block, self._tts.max_part_bytes):
            if self._language is None:
                self._language = detect_language_code(part)
            self._spoken.put_nowait(asyncio.create_task(self._speak(part, self._language)))
        if self._publisher is None:
            self._publisher = asyncio.create_task(self._publish())

    async def _speak(self, part: str, language: str) -> bytes:
        async with self._gate:
            return await self._tts.speak_part(part, language)

    async def _publish(self) -> None:
        while (part := await self._spoken.get()) is not None:
            try:
                samples = await part
            except SpeechSynthesisError as exc:
                log.warning("live_speech_part_failed", turn_id=self._turn_id, error=str(exc)[:200])
                self._missed = True
                continue
            self._samples.append(samples)
            try:
                audio = await self._encode(samples, self._tts.sample_rate, AudioEncoding.MP3)
                await self._stream.publish(self._turn_id, audio)
            except (SpeechSynthesisError, RedisError, OSError) as exc:
                log.warning("live_speech_publish_failed", turn_id=self._turn_id, error=str(exc))

    async def _end(self) -> None:
        try:
            await self._stream.end(self._turn_id)
        except (RedisError, OSError) as exc:
            log.warning("live_speech_end_failed", turn_id=self._turn_id, error=str(exc))
