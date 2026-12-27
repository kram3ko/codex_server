from contextlib import AbstractAsyncContextManager

from app.config import settings
from app.db.base import SessionLocal
from app.services.cache.default import cache
from app.services.chats.default import chat_service
from app.services.codex.client import CodexClient
from app.services.codex.codex_remote import one_shot_client
from app.services.codex.runner import open_codex_turn
from app.services.messages.default import message_service
from app.services.turns.default import turn_service
from app.services.voice_calls.lock import CallLock
from app.services.voice_calls.service import VoiceCalls
from app.services.voice_calls.voices import CallVoices

call_lock = CallLock(cache.current, settings.VOICE_CALL_MAX_SECONDS)


def _open_client(
    chat_id: int, user_id: int, is_admin: bool
) -> AbstractAsyncContextManager[CodexClient]:
    return open_codex_turn(chat_id, user_id=user_id, is_admin=is_admin)


voice_calls = VoiceCalls(
    SessionLocal,
    _open_client,
    call_lock,
    chat_service,
    turn_service,
    message_service,
    settings.VOICE_CALL_MAX_SECONDS,
)

call_voices = CallVoices(SessionLocal, one_shot_client)
