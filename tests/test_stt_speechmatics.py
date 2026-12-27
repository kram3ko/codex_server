import io
from collections.abc import Callable

import httpx2
import orjson
import pytest

from app.config import settings
from app.services.stt.base import AudioTranscriptionError
from app.services.stt.speechmatics import SpeechmaticsSTT
from app.utils.loop_scoped import LoopScoped

type Handler = Callable[[httpx2.Request], httpx2.Response]

JOB = "job-1"


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEECHMATICS_API_KEY", "key")
    monkeypatch.setattr(settings, "STT_POLL_INTERVAL_SECONDS", 0)


def _stt(handler: Handler) -> SpeechmaticsSTT:
    transport = httpx2.MockTransport(handler)
    return SpeechmaticsSTT(LoopScoped(lambda: httpx2.AsyncClient(transport=transport)))


def _service(statuses: list[dict[str, object]], seen: list[httpx2.Request]) -> Handler:
    """Speechmatics as the backend talks to it: a job is taken, its status is
    told poll by poll, and the transcript is handed out once asked for."""
    polls = iter(statuses)

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx2.Response(201, json={"id": JOB})
        if request.url.path.endswith("/transcript"):
            return httpx2.Response(200, text="  hello there \n")
        return httpx2.Response(200, json={"job": next(polls)})

    return handler


async def test_audio_is_sent_once_and_the_transcript_read_when_the_job_is_done() -> None:
    seen: list[httpx2.Request] = []
    stt = _stt(_service([{"status": "running"}, {"status": "done"}], seen))

    text = await stt.transcribe(io.BytesIO(b"sound"), "voice.ogg")

    assert text == "hello there"
    submit, *polls, transcript = seen
    assert submit.headers["Authorization"] == "Bearer key"
    body = submit.read()
    assert b'filename="voice.ogg"' in body
    assert b"sound" in body
    config = orjson.dumps(
        {"type": "transcription", "transcription_config": {"language": "auto", "model": "enhanced"}}
    )
    assert config in body
    assert [poll.url.path for poll in polls] == [f"/v2/jobs/{JOB}"] * 2
    assert transcript.url.params["format"] == "txt"


async def test_a_recording_with_nothing_said_is_an_empty_transcript() -> None:
    rejected = {"status": "rejected", "errors": [{"message": "No speech found in the audio"}]}
    stt = _stt(_service([rejected], []))

    assert await stt.transcribe(io.BytesIO(b"hush"), "voice.ogg") == ""


async def test_a_rejected_job_is_told_with_its_reason() -> None:
    rejected = {"status": "rejected", "errors": [{"message": "unsupported audio"}]}
    stt = _stt(_service([rejected], []))

    with pytest.raises(AudioTranscriptionError, match="unsupported audio"):
        await stt.transcribe(io.BytesIO(b"noise"), "voice.ogg")


async def test_a_refused_key_is_a_transcription_failure() -> None:
    stt = _stt(lambda _request: httpx2.Response(401, json={"detail": "bad key"}))

    with pytest.raises(AudioTranscriptionError):
        await stt.transcribe(io.BytesIO(b"sound"), "voice.ogg")


async def test_one_lost_status_poll_does_not_fail_the_transcription() -> None:
    seen: list[httpx2.Request] = []
    service = _service([{"status": "done"}], seen)
    dropped = False

    def flaky(request: httpx2.Request) -> httpx2.Response:
        nonlocal dropped
        if request.method == "GET" and not dropped:
            dropped = True
            raise httpx2.ConnectError("connection reset", request=request)
        return service(request)

    assert await _stt(flaky).transcribe(io.BytesIO(b"sound"), "voice.ogg") == "hello there"


async def test_without_a_key_nothing_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEECHMATICS_API_KEY", "")
    seen: list[httpx2.Request] = []
    stt = _stt(_service([], seen))

    assert await stt.transcribe(io.BytesIO(b"sound"), "voice.ogg") == ""
    assert seen == []
