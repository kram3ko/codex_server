"""`TGHandlers.on_new`: a fresh thread, found from the stored chat, not a memory cache."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, create_autospec

import pytest
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, ChatSource, User, UserRole
from app.services.turns.active import ActiveTurns
from app.tg import handlers
from app.tg.actors import TgActor, TgActors
from app.tg.albums import AlbumCollector
from app.tg.handlers import TGHandlers
from app.tg.turns import TgTurns

OWNER_ID = 1
MEMBER_ID = 2


def _command(user_id: int) -> Message:
    return Message.model_validate(
        {
            "message_id": 1,
            "date": datetime.now(UTC),
            "chat": {"id": -100, "type": "supergroup"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Someone"},
            "text": "/new",
        }
    )


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch):
    @asynccontextmanager
    async def sessions():
        yield create_autospec(AsyncSession, instance=True)

    monkeypatch.setattr(handlers, "SessionLocal", sessions)
    clear = AsyncMock()
    monkeypatch.setattr(handlers.chat_service, "set_codex_thread_id", clear)
    monkeypatch.setattr(handlers.event_service, "emit", AsyncMock())
    monkeypatch.setattr(Message, "answer", AsyncMock())
    chat = Chat(id=10, user_id=OWNER_ID, source=ChatSource.TELEGRAM, tg_chat_id=-100)
    actors = create_autospec(TgActors, instance=True)
    actors.of.side_effect = lambda message, sender: TgActor(
        user=User(id=sender.id, role=UserRole.USER, tg_user_id=sender.id), chat=chat
    )
    handler = TGHandlers(
        actors,
        create_autospec(TgTurns, instance=True),
        create_autospec(ActiveTurns, instance=True),
        create_autospec(AlbumCollector, instance=True),
    )
    return handler, clear


async def test_new_clears_the_thread_right_after_a_restart(setup):
    handler, clear = setup

    await handler.on_new(_command(OWNER_ID))

    clear.assert_awaited_once()
    assert clear.await_args.args[1:] == (10, None)


async def test_a_member_cannot_reset_a_shared_chat(setup):
    handler, clear = setup

    await handler.on_new(_command(MEMBER_ID))

    clear.assert_not_called()
