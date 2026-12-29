"""`GoogleTTS`: a reply spoken in parts, joined in order, encoded once."""

import base64
import io
import wave
from typing import Any

import httpx2
import pytest

from app.config import settings
from app.services.tts.base import AudioEncoding, SpeechSynthesisError
from app.services.tts.google import GoogleTTS

_RATE = 24_000


def _wav(samples: bytes, rate: int = _RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(samples)
    return out.getvalue()


def _reply(audio: bytes, status: int = 200) -> httpx2.Response:
    body: dict[str, Any] = {"audioContent": base64.b64encode(audio).decode()}
    if status != 200:
        body = {"error": {"message": "sentence too long"}}
    return httpx2.Response(status, json=body)


class _Google:
    """Speaks each part as two bytes: the number of the part's first sentence."""

    def __init__(self, status: int = 200, rate: int = _RATE) -> None:
        self.texts: list[str] = []
        self._status = status
        self._rate = rate

    async def post(self, payload: dict[str, Any], api_key: str) -> httpx2.Response:
        assert api_key == "key"
        assert payload["audioConfig"] == {"audioEncoding": "LINEAR16", "sampleRateHertz": _RATE}
        text = payload["input"]["text"]
        self.texts.append(text)
        first = int(text.split()[3].rstrip(",")) if text.startswith("Это") else 0
        return _reply(_wav(first.to_bytes(2, "little"), self._rate), self._status)


class _Encoder:
    def __init__(self) -> None:
        self.calls: list[tuple[bytes, int, AudioEncoding]] = []

    async def encode(self, pcm: bytes, rate: int, encoding: AudioEncoding) -> bytes:
        self.calls.append((pcm, rate, encoding))
        return b"OggS..."


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GOOGLE_TTS_API_KEY", "key")


async def test_a_long_reply_is_spoken_whole_as_one_file() -> None:
    google, encoder = _Google(), _Encoder()
    tts = GoogleTTS(google.post, encoder.encode)
    reply = " ".join(f"Это предложение номер {n}, оно про голос." for n in range(300))

    audio = await tts.synthesize(reply, AudioEncoding.OGG_OPUS)

    assert audio == b"OggS..."
    assert len(google.texts) > 1
    assert " ".join(google.texts) == reply
    [(pcm, rate, encoding)] = encoder.calls
    assert (rate, encoding) == (_RATE, AudioEncoding.OGG_OPUS)
    firsts = [int.from_bytes(pcm[i : i + 2], "little") for i in range(0, len(pcm), 2)]
    assert len(firsts) == len(google.texts)
    assert firsts == sorted(firsts)
    assert firsts[0] == 0


async def test_a_refused_part_means_no_voice() -> None:
    tts = GoogleTTS(_Google(status=400).post, _Encoder().encode)

    with pytest.raises(SpeechSynthesisError, match="sentence too long"):
        await tts.synthesize("Привет.", AudioEncoding.OGG_OPUS)


async def test_audio_at_another_rate_is_refused() -> None:
    tts = GoogleTTS(_Google(rate=16_000).post, _Encoder().encode)

    with pytest.raises(SpeechSynthesisError, match="another format"):
        await tts.synthesize("Привет.", AudioEncoding.OGG_OPUS)


async def test_nothing_to_speak_asks_google_nothing() -> None:
    google = _Google()
    tts = GoogleTTS(google.post, _Encoder().encode)

    with pytest.raises(SpeechSynthesisError, match="nothing to speak"):
        await tts.synthesize("```\nx = 1\n```", AudioEncoding.OGG_OPUS)
    assert google.texts == []
