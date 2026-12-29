"""`TgBranches`: a revert is done as the person who pressed, never as the chat's owner."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, create_autospec

from aiogram.types import CallbackQuery

from app.models import Chat, ChatSource, User, UserRole
from app.services.chat_branching.service import BranchChatMissing, ChatBranching
from app.services.chats.service import ChatService
from app.tg.actors import TgActor, TgActors
from app.tg.branches import TgBranches

OWNER_ID = 1
MEMBER_ID = 2


async def test_a_member_pressing_revert_is_checked_as_themselves(monkeypatch):
    chat = Chat(id=10, user_id=OWNER_ID, source=ChatSource.TELEGRAM, tg_chat_id=-100)
    actors = create_autospec(TgActors, instance=True)
    actors.of.side_effect = lambda message, sender: TgActor(
        user=User(id=sender.id, role=UserRole.USER, tg_user_id=sender.id), chat=chat
    )
    branching = create_autospec(ChatBranching, instance=True)
    branching.revert.side_effect = BranchChatMissing("chat not found")
    answer = AsyncMock()
    monkeypatch.setattr(CallbackQuery, "answer", answer)
    press = CallbackQuery.model_validate(
        {
            "id": "q",
            "chat_instance": "c",
            "data": "branch:revert:7",
            "from": {"id": MEMBER_ID, "is_bot": False, "first_name": "Member"},
            "message": {
                "message_id": 3,
                "date": datetime.now(UTC),
                "chat": {"id": -100, "type": "supergroup"},
                "text": "revert?",
            },
        }
    )

    await TgBranches(actors, branching, create_autospec(ChatService, instance=True)).on_callback(
        press
    )

    assert branching.revert.await_args.args[0].id == MEMBER_ID
    assert answer.await_args.kwargs.get("show_alert") is True
