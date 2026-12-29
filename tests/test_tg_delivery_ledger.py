"""`DeliveryLedger` against a real database: what reached Telegram survives a restart."""

from datetime import UTC, datetime, timedelta
from itertools import count

from app.models import (
    Chat,
    ChatSource,
    Message,
    MessageRole,
    Turn,
    TurnStatus,
    User,
    UserRole,
)
from app.tg.delivery.ledger import DeliveryLedger

_TG_IDS = count(1)


async def _turn(db, source: ChatSource = ChatSource.TELEGRAM) -> Turn:
    user = User(role=UserRole.USER, tg_user_id=next(_TG_IDS))
    db.add(user)
    await db.flush()
    chat = Chat(user_id=user.id, source=source, tg_chat_id=next(_TG_IDS))
    db.add(chat)
    await db.flush()
    asked = Message(chat_id=chat.id, role=MessageRole.USER, text="hi")
    db.add(asked)
    await db.flush()
    turn = Turn(
        chat_id=chat.id,
        user_id=user.id,
        user_message_id=asked.id,
        status=TurnStatus.RUNNING,
        stream_key="stream",
        heartbeat_at=datetime.now(UTC),
    )
    db.add(turn)
    await db.flush()
    return turn


async def test_progress_and_delivery_are_kept(database_sessions):
    ledger = DeliveryLedger(database_sessions)
    async with database_sessions() as db:
        turn = await _turn(db)
        await db.commit()

    first = await ledger.state(turn.id)
    await ledger.shown(turn.id, 120)
    await ledger.sent_parts(turn.id, 2)
    again = await ledger.state(turn.id)

    assert (first.parts_sent, first.shown_chars) == (0, None)
    assert (again.parts_sent, again.shown_chars) == (2, 120)
    assert not await ledger.is_delivered(turn.id)
    await ledger.delivered(turn.id)
    assert await ledger.is_delivered(turn.id)


async def test_failed_attempts_are_counted(database_sessions):
    ledger = DeliveryLedger(database_sessions)
    async with database_sessions() as db:
        turn = await _turn(db)
        await db.commit()
    await ledger.state(turn.id)

    assert [await ledger.failed_attempt(turn.id) for _ in range(3)] == [1, 2, 3]


async def test_recent_telegram_turns_not_delivered_are_left_for_recovery(database_sessions):
    ledger = DeliveryLedger(database_sessions)
    async with database_sessions() as db:
        pending = await _turn(db)
        await db.commit()
    async with database_sessions() as db:
        done = await _turn(db)
        await db.commit()
    async with database_sessions() as db:
        web = await _turn(db, ChatSource.WEB)
        await db.commit()
    await ledger.state(done.id)
    await ledger.delivered(done.id)

    since = datetime.now(UTC) - timedelta(hours=1)
    left = await ledger.undelivered(since)

    assert pending.id in left
    assert done.id not in left
    assert web.id not in left
