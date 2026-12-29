"""TTS backend contract — all text-to-speech providers implement this Protocol."""

from enum import StrEnum
from typing import Protocol


class SpeechSynthesisError(RuntimeError):
    pass


class AudioEncoding(StrEnum):
    # Telegram plays only OGG/Opus as a voice note; browsers play it too.
    OGG_OPUS = "OGG_OPUS"
    MP3 = "MP3"


class TTSBackend(Protocol):
    sample_rate: int
    max_part_bytes: int

    @property
    def enabled(self) -> bool: ...

    async def speak_part(self, text: str, language_code: str) -> bytes:
        """Plain text of at most `max_part_bytes`, as mono 16-bit samples at `sample_rate`."""
        ...

    async def synthesize(
        self, text: str, encoding: AudioEncoding, language_code: str | None = None
    ) -> bytes:
        """The whole of `text`, spoken, as one audio file.

        `language_code` — BCP-47; if None, backend autodetects from text.
        """
        ...


class NullTTS:
    """Fallback when no TTS credentials are configured. Not enabled."""

    enabled: bool = False
    sample_rate: int = 24_000
    max_part_bytes: int = 1500

    async def speak_part(self, text: str, language_code: str) -> bytes:
        raise SpeechSynthesisError("no TTS backend configured")

    async def synthesize(
        self, text: str, encoding: AudioEncoding, language_code: str | None = None
    ) -> bytes:
        raise SpeechSynthesisError("no TTS backend configured")
