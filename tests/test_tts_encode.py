"""`encode_pcm` with the real ffmpeg: raw samples come out as a playable file."""

import shutil

import pytest

from app.services.tts.base import AudioEncoding, SpeechSynthesisError
from app.services.tts.encode import encode_pcm

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

_SECOND_OF_SILENCE = bytes(2 * 24_000)


async def test_samples_become_ogg_opus() -> None:
    audio = await encode_pcm(_SECOND_OF_SILENCE, 24_000, AudioEncoding.OGG_OPUS)

    assert audio.startswith(b"OggS")
    assert b"OpusHead" in audio[:200]


async def test_samples_become_mp3() -> None:
    audio = await encode_pcm(_SECOND_OF_SILENCE, 24_000, AudioEncoding.MP3)

    assert audio[:3] == b"ID3" or audio[0] == 0xFF


async def test_a_rate_ffmpeg_cannot_take_is_an_error() -> None:
    with pytest.raises(SpeechSynthesisError):
        await encode_pcm(_SECOND_OF_SILENCE, 0, AudioEncoding.OGG_OPUS)
