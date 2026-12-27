"""`CallVoices` with the Codex account and the database replaced by spec'd mocks."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from unittest.mock import create_autospec

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User, UserRole
from app.services.codex.client import CodexClient
from app.services.voice_calls.schemas import CallVoice
from app.services.voice_calls.service import CallNotAllowed
from app.services.voice_calls.voices import CallVoices, UnknownVoice

ACCOUNT_VOICES = {
    "selected": "maple",
    "voices": [
        {"voice": "maple", "name": "Maple", "description": "Cheerful", "previewUrl": "https://a/m"},
        {"voice": "ivy", "name": "Ivy", "accent": "English (United Kingdom)"},
    ],
}


class _Fixture:
    def __init__(self) -> None:
        self.client = create_autospec(CodexClient, instance=True)
        self.client.call.return_value = ACCOUNT_VOICES
        self.db = create_autospec(AsyncSession, instance=True)
        self.stored = User(id=1, role=UserRole.USER, voice_calls=True)
        self.db.get.return_value = self.stored

    def voices(self) -> CallVoices:
        @asynccontextmanager
        async def sessions() -> AsyncIterator[AsyncSession]:
            yield self.db

        @asynccontextmanager
        async def open_account(_admin: bool) -> AsyncIterator[CodexClient]:
            yield self.client

        return CallVoices(sessions, open_account)


def _caller(voice: str | None = None) -> User:
    return User(id=1, role=UserRole.USER, voice_calls=True, call_voice=voice)


async def test_the_caller_sees_the_account_voices_with_their_own_choice_selected() -> None:
    choice = await _Fixture().voices().list(_caller("ivy"))

    assert choice.selected == "ivy"
    assert choice.voices[0] == CallVoice(
        voice="maple", name="Maple", description="Cheerful", preview_url="https://a/m"
    )


async def test_without_a_choice_of_their_own_the_account_voice_is_selected() -> None:
    choice = await _Fixture().voices().list(_caller())

    assert choice.selected == "maple"


async def test_a_chosen_voice_is_kept_for_the_caller() -> None:
    fixture = _Fixture()

    await fixture.voices().choose(_caller(), "ivy")

    assert fixture.stored.call_voice == "ivy"
    fixture.db.commit.assert_awaited_once()


async def test_a_voice_the_account_does_not_offer_is_refused() -> None:
    fixture = _Fixture()

    with pytest.raises(UnknownVoice):
        await fixture.voices().choose(_caller(), "nobody")

    fixture.db.commit.assert_not_awaited()


async def test_someone_without_calls_gets_no_voices() -> None:
    with pytest.raises(CallNotAllowed):
        await _Fixture().voices().list(User(id=2, role=UserRole.USER, voice_calls=False))
