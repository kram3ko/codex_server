"""`pcm_chunks` with the real ffmpeg: a recording comes out as raw samples."""

import io
import shutil
import wave

import pytest

from app.services.stt.base import PCM_SAMPLE_RATE
from app.services.stt.decode import AudioDecodeError, pcm_chunks

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _wav(seconds: float, rate: int = 44_100) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(b"\x00\x00\x00\x00" * int(rate * seconds))
    return out.getvalue()


async def test_a_recording_becomes_mono_16_bit_samples_at_the_recogniser_rate() -> None:
    pcm = b"".join([chunk async for chunk in pcm_chunks(_wav(1.0))])

    assert abs(len(pcm) - PCM_SAMPLE_RATE * 2) <= 64


async def test_something_that_is_not_audio_is_told() -> None:
    with pytest.raises(AudioDecodeError):
        _ = [chunk async for chunk in pcm_chunks(b"not a recording")]
