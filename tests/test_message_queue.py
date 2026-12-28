"""`MessageQueueService` against a real database: order, the cap, and taking."""

import pytest

from app.models import Chat, ChatSource, User, UserRole
from app.services.message_queue.service import MessageQueueService, QueueFull


async def _chat(db) -> Chat:
    user = User(role=UserRole.USER, email="queue@example.com")
    db.add(user)
    await db.flush()
    chat = Chat(user_id=user.id, source=ChatSource.WEB)
    db.add(chat)
    await db.flush()
    return chat


async def _add(queue: MessageQueueService, db, chat: Chat, text: str):
    return await queue.add(db, chat_id=chat.id, user_id=chat.user_id, text=text, upload_ids=[])


async def test_messages_come_out_in_the_order_they_were_queued(database_sessions) -> None:
    queue = MessageQueueService(max_per_chat=5)
    async with database_sessions() as db:
        chat = await _chat(db)
        await _add(queue, db, chat, "first")
        await _add(queue, db, chat, "second")

        taken = await queue.take_next(db, chat.id)

        assert taken is not None and taken.text == "first"
        assert [row.text for row in await queue.list(db, chat.id)] == ["second"]


async def test_the_queue_refuses_a_message_past_its_cap(database_sessions) -> None:
    queue = MessageQueueService(max_per_chat=1)
    async with database_sessions() as db:
        chat = await _chat(db)
        await _add(queue, db, chat, "first")

        with pytest.raises(QueueFull):
            await _add(queue, db, chat, "second")


async def test_a_message_is_removed_only_from_its_own_chat(database_sessions) -> None:
    queue = MessageQueueService(max_per_chat=5)
    async with database_sessions() as db:
        chat = await _chat(db)
        queued = await _add(queue, db, chat, "first")

        assert await queue.remove(db, chat.id + 1, queued.id) is False
        assert await queue.remove(db, chat.id, queued.id) is True
        assert await queue.list(db, chat.id) == []


async def test_a_message_put_back_takes_its_old_place(database_sessions) -> None:
    queue = MessageQueueService(max_per_chat=5)
    async with database_sessions() as db:
        chat = await _chat(db)
        await _add(queue, db, chat, "first")
        await _add(queue, db, chat, "second")
        taken = await queue.take_next(db, chat.id)
        assert taken is not None

        await queue.put_back(db, taken)

        assert [row.text for row in await queue.list(db, chat.id)] == ["first", "second"]
