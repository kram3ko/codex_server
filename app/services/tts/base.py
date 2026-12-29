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
    @property
    def enabled(self) -> bool: ...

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

    async def synthesize(
        self, text: str, encoding: AudioEncoding, language_code: str | None = None
    ) -> bytes:
        raise SpeechSynthesisError("no TTS backend configured")
