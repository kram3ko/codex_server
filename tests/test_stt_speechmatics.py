"""`SpeechmaticsSTT` against a scripted realtime session."""

import asyncio
import io
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import orjson
import pytest
import websockets
from websockets.frames import Close

from app.config import settings
from app.services.stt import speechmatics
from app.services.stt.base import AudioTranscriptionError
from app.services.stt.speechmatics import Socket, SpeechmaticsSTT


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEECHMATICS_API_KEY", "key")
    monkeypatch.setattr(speechmatics, "_BUSY_RETRY_SECONDS", 0)


def _say(**message: object) -> str:
    return orjson.dumps(message).decode()


class _Session:
    """One socket: acknowledges each chunk as Speechmatics does, records what
    was sent, and answers with a fixed script once the audio has ended."""

    def __init__(self, replies: list[str], *, refuse: int | None = None) -> None:
        self.replies = replies
        self.refuse = refuse
        self.sent: list[str | bytes] = []
        self.most_unacknowledged = 0
        self._unacknowledged = 0
        # None closes the socket, as Speechmatics does after the script.
        self._inbox: asyncio.Queue[str | None] = asyncio.Queue()

    async def send(self, message: str | bytes) -> None:
        self.sent.append(message)
        if isinstance(message, bytes):
            self._unacknowledged += 1
            self.most_unacknowledged = max(self.most_unacknowledged, self._unacknowledged)
            await self._inbox.put(_say(message="AudioAdded", seq_no=len(self.sent) - 1))
        elif "EndOfStream" in message:
            for reply in self.replies:
                await self._inbox.put(reply)
            await self._inbox.put(None)

    async def __aiter__(self) -> AsyncIterator[str]:
        if self.refuse is not None:
            raise websockets.ConnectionClosedError(Close(self.refuse, "busy"), None)
        while (reply := await self._inbox.get()) is not None:
            if "AudioAdded" in reply:
                self._unacknowledged -= 1
            yield reply


class _Speechmatics:
    def __init__(self, *sessions: _Session) -> None:
        self.sessions = list(sessions)
        self.opened: list[tuple[str, dict[str, str]]] = []

    @asynccontextmanager
    async def connect(self, url: str, headers: dict[str, str]) -> AsyncIterator[Socket]:
        self.opened.append((url, headers))
        yield self.sessions.pop(0)


async def _as_pcm(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), 4096):
        yield data[start : start + 4096]


def _stt(service: _Speechmatics) -> SpeechmaticsSTT:
    return SpeechmaticsSTT(service.connect, _as_pcm)


def _transcript(text: str) -> str:
    return _say(message="AddTranscript", metadata={"transcript": text}, results=[])


async def test_the_file_is_streamed_and_final_segments_are_joined() -> None:
    session = _Session(
        [
            _say(message="RecognitionStarted", id="s1"),
            _transcript("Привіт, "),
            _transcript("how are you? "),
            _say(message="EndOfTranscript"),
        ]
    )
    service = _Speechmatics(session)
    stt = _stt(service)

    text = await stt.transcribe(io.BytesIO(b"x" * 10_000), "voice.ogg")

    assert text == "Привіт, how are you?"
    assert service.opened[0][1] == {"Authorization": "Bearer key"}
    start, *audio, end = session.sent
    assert orjson.loads(start) == {
        "message": "StartRecognition",
        "audio_format": {"type": "raw", "encoding": "pcm_s16le", "sample_rate": 16000},
        "transcription_config": {"language": "multi", "model": "melia-1"},
    }
    assert b"".join(chunk for chunk in audio if isinstance(chunk, bytes)) == b"x" * 10_000
    assert orjson.loads(end) == {"message": "EndOfStream", "last_seq_no": len(audio)}


async def test_a_recording_with_nothing_said_is_an_empty_transcript() -> None:
    stt = _stt(_Speechmatics(_Session([_say(message="EndOfTranscript")])))

    assert await stt.transcribe(io.BytesIO(b"sound"), "voice.ogg") == ""


async def test_a_session_over_the_plan_limit_is_tried_again() -> None:
    busy = _Session([], refuse=4005)
    done = _Session([_transcript("hello"), _say(message="EndOfTranscript")])
    service = _Speechmatics(busy, done)

    text = await _stt(service).transcribe(io.BytesIO(b"sound"), "voice.ogg")

    assert text == "hello"
    assert len(service.opened) == 2


async def test_a_refused_key_is_a_transcription_failure() -> None:
    session = _Session([_say(message="Error", type="not_authorised", reason="bad key")])
    stt = _stt(_Speechmatics(session))

    with pytest.raises(AudioTranscriptionError, match="not_authorised"):
        await stt.transcribe(io.BytesIO(b"sound"), "voice.ogg")


async def test_a_session_cut_short_is_a_transcription_failure() -> None:
    stt = _stt(_Speechmatics(_Session([_transcript("half")])))

    with pytest.raises(AudioTranscriptionError, match="ended before"):
        await stt.transcribe(io.BytesIO(b"sound"), "voice.ogg")


async def test_without_a_key_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEECHMATICS_API_KEY", "")
    service = _Speechmatics()

    assert await _stt(service).transcribe(io.BytesIO(b"x"), "v.ogg") == ""
    assert service.opened == []


async def test_audio_goes_only_a_few_chunks_ahead_of_what_was_acknowledged() -> None:
    session = _Session([_say(message="EndOfTranscript")])

    await _stt(_Speechmatics(session)).transcribe(io.BytesIO(b"x" * 4096 * 40), "long.ogg")

    assert sum(isinstance(sent, bytes) for sent in session.sent) == 40
    assert session.most_unacknowledged <= 16
