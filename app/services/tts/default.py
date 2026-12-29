"""Process-wide TTS singleton — picked by configured credentials."""

import structlog

from app.services.cache.default import binary_cache, cache
from app.services.signals import Signal
from app.services.tts.base import NullTTS, TTSBackend
from app.services.tts.google import GoogleTTS
from app.services.tts.live import SpeechStream
from app.services.tts.spoken import SpokenReplies

log = structlog.get_logger(__name__)


def _build() -> TTSBackend:
    google = GoogleTTS()
    if google.enabled:
        log.info("tts_selected", backend="google")
        return google
    log.info("tts_selected", backend="none")
    return NullTTS()


tts_service: TTSBackend = _build()
spoken_replies = SpokenReplies(cache.current, Signal(cache.current, "tts:spoken"))
speech_stream = SpeechStream(binary_cache.current)
