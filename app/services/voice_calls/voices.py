"""Which voice Codex speaks with in a user's calls.

Codex keeps one voice per ChatGPT account, so each user's choice is kept
here and applied to the account as their call starts.
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User, UserRole
from app.services.codex.client import CodexClient
from app.services.codex.shared import Method
from app.services.voice_calls.schemas import CallVoice, VoiceChoice
from app.services.voice_calls.service import CallNotAllowed

type AccountOpener = Callable[[bool], AbstractAsyncContextManager[CodexClient]]


class UnknownVoice(Exception):
    pass


class CallVoices:
    def __init__(self, sessions: Callable[[], AsyncSession], open_account: AccountOpener) -> None:
        self._sessions = sessions
        self._open_account = open_account

    async def list(self, user: User) -> VoiceChoice:
        if not user.can_call:
            raise CallNotAllowed("voice calls are not enabled for this account")
        async with self._open_account(user.role is UserRole.ADMIN) as client:
            settings = await client.call(Method.ACCOUNT_VOICE_SETTINGS_READ, {})
        voices = [_voice_of(option) for option in settings["voices"]]
        offered = {voice.voice for voice in voices}
        selected = user.call_voice if user.call_voice in offered else settings["selected"]
        return VoiceChoice(selected=selected, voices=voices)

    async def choose(self, user: User, voice: str) -> None:
        if voice not in {option.voice for option in (await self.list(user)).voices}:
            raise UnknownVoice(f"no voice named {voice!r}")
        async with self._sessions() as db:
            stored = await db.get(User, user.id)
            if stored is not None:
                stored.call_voice = voice
                await db.commit()


def _voice_of(option: dict[str, Any]) -> CallVoice:
    return CallVoice(
        voice=option["voice"],
        name=option["name"],
        description=option.get("description"),
        accent=option.get("accent"),
        preview_url=option.get("previewUrl"),
    )
