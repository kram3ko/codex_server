"""Google Cloud Text-to-Speech backend (REST v1, API key auth).

One request takes at most 5000 bytes of text, and a Chirp voice renders
slowly (seconds per sentence), so a reply is spoken in small parts side by
side and is ready in about the time of one part, however long it is. Each
part comes back as raw samples at one rate; they are joined in order and
encoded once, into a single file.
"""

import asyncio
import base64
import io
import wave
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import structlog

from app.config import settings
from app.services.http.default import http_client
from app.services.tts.base import AudioEncoding, SpeechSynthesisError
from app.services.tts.encode import encode_pcm
from app.services.tts.lang import detect_language_code, voice_for_language
from app.services.tts.speech_text import speech_parts
from app.utils.together import together

log = structlog.get_logger(__name__)

_ENDPOINT = "https://texttospeech.googleapis.com/v1/text:synthesize"
_TIMEOUT_S = 60.0
_MAX_PART_BYTES = 1500
_PARTS_AT_ONCE = 8
_SAMPLE_RATE = 24_000

type Post = Callable[[dict[str, Any], str], Awaitable[httpx2.Response]]
type Encode = Callable[[bytes, int, AudioEncoding], Awaitable[bytes]]


async def _post(payload: dict[str, Any], api_key: str) -> httpx2.Response:
    return await http_client.current().post(
        _ENDPOINT, params={"key": api_key}, json=payload, timeout=_TIMEOUT_S
    )


class GoogleTTS:
    sample_rate = _SAMPLE_RATE
    max_part_bytes = _MAX_PART_BYTES

    def __init__(self, post: Post = _post, encode: Encode = encode_pcm) -> None:
        self._post = post
        self._encode = encode
        self._api_key = settings.GOOGLE_TTS_API_KEY.strip()

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def synthesize(
        self, text: str, encoding: AudioEncoding, language_code: str | None = None
    ) -> bytes:
        if not self.enabled:
            raise SpeechSynthesisError("GOOGLE_TTS_API_KEY is not set")
        parts = speech_parts(text, _MAX_PART_BYTES)
        if not parts:
            raise SpeechSynthesisError("nothing to speak")

        language = language_code or detect_language_code(" ".join(parts))
        voice = _voice(language)
        samples: list[bytes] = [b""] * len(parts)
        gate = asyncio.Semaphore(_PARTS_AT_ONCE)

        async def speak(index: int) -> None:
            async with gate:
                samples[index] = await self._speak(parts[index], voice)

        await together(*(speak(index) for index in range(len(parts))))
        audio = await self._encode(b"".join(samples), _SAMPLE_RATE, encoding)
        log.info(
            "google_tts_synthesized",
            language=language,
            voice=voice.get("name", "default"),
            encoding=encoding,
            parts=len(parts),
            bytes=len(audio),
        )
        return audio

    async def speak_part(self, text: str, language_code: str) -> bytes:
        """One part of plain text, at most `max_part_bytes`, as raw samples."""
        if not self.enabled:
            raise SpeechSynthesisError("GOOGLE_TTS_API_KEY is not set")
        return await self._speak(text, _voice(language_code))

    async def _speak(self, text: str, voice: dict[str, str]) -> bytes:
        payload = {
            "input": {"text": text},
            "voice": voice,
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": _SAMPLE_RATE},
        }
        try:
            resp = await self._post(payload, self._api_key)
        except httpx2.HTTPError as exc:
            raise SpeechSynthesisError(f"Google TTS request failed: {exc}") from exc
        if resp.status_code != 200:
            raise SpeechSynthesisError(
                f"Google TTS HTTP {resp.status_code}: {_extract_error(resp)}"
            )
        audio_b64 = resp.json().get("audioContent")
        if not audio_b64:
            raise SpeechSynthesisError("Google TTS returned no audioContent")
        return _pcm_frames(base64.b64decode(audio_b64))


def _voice(language: str) -> dict[str, str]:
    voice = {"languageCode": language}
    name = voice_for_language(language)
    if name:
        voice["name"] = name
    return voice


def _pcm_frames(wav: bytes) -> bytes:
    # LINEAR16 comes as a WAV file; only its samples are joined.
    try:
        with wave.open(io.BytesIO(wav)) as audio:
            if audio.getframerate() != _SAMPLE_RATE or audio.getnchannels() != 1:
                raise SpeechSynthesisError("Google TTS returned audio in another format")
            return audio.readframes(audio.getnframes())
    except (wave.Error, EOFError) as exc:
        raise SpeechSynthesisError(f"Google TTS returned unreadable audio: {exc}") from exc


def _extract_error(resp: httpx2.Response) -> str:
    try:
        body = resp.json()
        err = body.get("error") or {}
        return str(err.get("message") or body)[:300]
    except ValueError:
        return resp.text[:300]
