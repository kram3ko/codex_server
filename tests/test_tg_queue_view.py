"""`TgQueueView`: who may drop a queued message in a shared chat."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, create_autospec

import pytest
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, ChatSource, QueuedMessage, User, UserRole
from app.services.message_queue.drain import QueueDrain
from app.services.message_queue.service import MessageQueueService
from app.tg import queue_view
from app.tg.actors import TgActor, TgActors
from app.tg.queue_view import TgQueueView
from app.tg.turns import TgTurns

OWNER_ID = 1
MEMBER_ID = 2
QUEUED_ID = 5


def _press(data: str, user_id: int) -> CallbackQuery:
    return CallbackQuery.model_validate(
        {
            "id": "q",
            "chat_instance": "c",
            "data": data,
            "from": {"id": user_id, "is_bot": False, "first_name": "Member"},
            "message": {
                "message_id": 3,
                "date": datetime.now(UTC),
                "chat": {"id": -100, "type": "supergroup"},
                "text": "queue",
            },
        }
    )


@pytest.fixture
def view(monkeypatch: pytest.MonkeyPatch):
    @asynccontextmanager
    async def sessions():
        yield create_autospec(AsyncSession, instance=True)

    monkeypatch.setattr(queue_view, "SessionLocal", sessions)
    queue = create_autospec(MessageQueueService, instance=True)
    queue.list.return_value = [
        QueuedMessage(id=QUEUED_ID, chat_id=10, user_id=OWNER_ID, text="owner's", upload_ids=[])
    ]
    actors = create_autospec(TgActors, instance=True)
    chat = Chat(id=10, user_id=OWNER_ID, source=ChatSource.TELEGRAM, tg_chat_id=-100)
    actors.of.side_effect = lambda message, sender: TgActor(
        user=User(id=sender.id, role=UserRole.USER, tg_user_id=sender.id), chat=chat
    )
    view = TgQueueView(
        actors,
        create_autospec(TgTurns, instance=True),
        queue,
        create_autospec(QueueDrain, instance=True),
    )
    return view, queue


async def test_a_member_cannot_drop_the_owners_message(view, monkeypatch):
    view, queue = view
    press = _press(f"queue:drop:{QUEUED_ID}", MEMBER_ID)
    answer = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)

    await view.on_callback(press)

    queue.remove.assert_not_called()
    assert answer.await_args.kwargs.get("show_alert") is True


async def test_the_owner_drops_a_message(view, monkeypatch):
    view, queue = view
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())
    monkeypatch.setattr(queue_view.Message, "edit_text", AsyncMock())

    await view.on_callback(_press(f"queue:drop:{QUEUED_ID}", OWNER_ID))

    queue.remove.assert_awaited_once()
