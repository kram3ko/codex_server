import pytest
from sqlalchemy import func, select

from app.models import Chat, ChatSource, Message, MessageRole, Turn, TurnStatus, User, UserRole
from app.services.codex.sidecar import SidecarName
from app.services.codex.snapshot import CodexTurnSnapshot
from app.services.turns import pipeline as chat_stream
from app.services.turns import recovery
from app.services.turns import result as recovery_result
from app.services.turns.result import collect_snapshot
from app.services.turns.schemas import TurnCreate


def test_snapshot_uses_final_answer_and_preserves_image():
    snapshot = CodexTurnSnapshot(
        id="turn",
        status="completed",
        items=[
            {"type": "userMessage", "content": []},
            {"type": "agentMessage", "text": "Checking...", "phase": "commentary"},
            {"type": "imageGeneration", "savedPath": "/images/result.png"},
            {"type": "agentMessage", "text": "Finished", "phase": "final_answer"},
        ],
    )
    result = collect_snapshot(snapshot)
    assert result.final_text == "Finished"
    assert [a.source for a in result.attachments] == ["/images/result.png"]


def test_snapshot_keeps_codex_notices():
    snapshot = CodexTurnSnapshot(
        id="turn",
        status="completed",
        items=[
            {"type": "contextCompaction", "id": "c1"},
            {"type": "agentMessage", "text": "Finished", "phase": "final_answer"},
        ],
    )
    assert collect_snapshot(snapshot).notices == [{"kind": "compacted", "text": ""}]


@pytest.mark.integration
@pytest.mark.parametrize("first", ["worker", "recovery"])
async def test_result_commits_once_across_worker_and_recovery(
    database_sessions, monkeypatch, first
):
    monkeypatch.setattr(recovery_result, "SessionLocal", database_sessions)
    monkeypatch.setattr(chat_stream, "SessionLocal", database_sessions)
    monkeypatch.setattr("app.services.turns.service._publish_after_commit", lambda *_: None)
    async with database_sessions() as db:
        user = User(role=UserRole.ADMIN)
        db.add(user)
        await db.flush()
        chat = Chat(user_id=user.id, source=ChatSource.WEB)
        db.add(chat)
        await db.flush()
        msg = Message(chat_id=chat.id, role=MessageRole.USER, text="request")
        db.add(msg)
        await db.flush()
        turn = await recovery.turn_service.create_starting(
            db,
            TurnCreate(
                chat_id=chat.id,
                user_id=user.id,
                user_message_id=msg.id,
                sidecar=SidecarName.ADMIN,
            ),
        )
        await recovery.turn_service.mark_running(db, turn.id, "thread", "turn")
        partial = Message(
            chat_id=chat.id,
            role=MessageRole.ASSISTANT,
            text="partial",
            meta={"partial": True, "turn_id": turn.id},
        )
        db.add(partial)
        await db.commit()
    snapshot = CodexTurnSnapshot(
        id="turn",
        status="completed",
        items=[
            {"type": "agentMessage", "text": "complete answer", "phase": "final_answer"},
        ],
    )

    async def worker_result(text):
        return await chat_stream._finalize_turn_persist(
            chat.id,
            user.id,
            text,
            [],
            [],
            notices=[],
            client_id=None,
            turn_id=turn.id,
            partial_msg_ids=[],
        )

    if first == "worker":
        await worker_result("complete answer")
    else:
        assert await recovery_result.persist_recovered_turn(turn.id, snapshot)
    assert not await recovery_result.persist_recovered_turn(turn.id, snapshot)
    replay = await worker_result("late worker response")
    assert replay.text == "complete answer"
    async with database_sessions() as db:
        stored = await db.get(Turn, turn.id)
        assert stored.status == TurnStatus.COMPLETED
        answer = await db.get(Message, stored.assistant_message_id)
        assert answer.text == "complete answer"
        assert await db.get(Message, partial.id) is None
        count = await db.scalar(
            select(func.count())
            .select_from(Message)
            .where(
                Message.chat_id == chat.id,
                Message.role == MessageRole.ASSISTANT,
            )
        )
        assert count == 1


@pytest.mark.integration
async def test_interrupted_recovery_replaces_streamed_segments(database_sessions, monkeypatch):
    monkeypatch.setattr(recovery_result, "SessionLocal", database_sessions)
    monkeypatch.setattr("app.services.turns.service._publish_after_commit", lambda *_: None)
    async with database_sessions() as db:
        user = User(role=UserRole.ADMIN)
        db.add(user)
        await db.flush()
        chat = Chat(user_id=user.id, source=ChatSource.WEB)
        db.add(chat)
        await db.flush()
        msg = Message(chat_id=chat.id, role=MessageRole.USER, text="request")
        db.add(msg)
        await db.flush()
        turn = await recovery.turn_service.create_starting(
            db,
            TurnCreate(
                chat_id=chat.id,
                user_id=user.id,
                user_message_id=msg.id,
                sidecar=SidecarName.ADMIN,
            ),
        )
        await recovery.turn_service.mark_running(db, turn.id, "thread", "turn")
        for text in ("first ", "second"):
            db.add(
                Message(
                    chat_id=chat.id,
                    role=MessageRole.ASSISTANT,
                    text=text,
                    meta={"partial": True, "turn_id": turn.id},
                )
            )
        await db.commit()
    snapshot = CodexTurnSnapshot(
        id="turn",
        status="interrupted",
        items=[{"type": "agentMessage", "text": "first second", "phase": "commentary"}],
    )
    assert await recovery_result.persist_recovered_turn(turn.id, snapshot)
    async with database_sessions() as db:
        stored = await db.get(Turn, turn.id)
        assert stored.status == TurnStatus.CANCELLED
        rows = (
            await db.scalars(
                select(Message).where(
                    Message.chat_id == chat.id, Message.role == MessageRole.ASSISTANT
                )
            )
        ).all()
        assert [r.text for r in rows] == ["first second"]
        assert rows[0].meta == {"partial": True, "turn_id": turn.id}
        assert stored.assistant_message_id == rows[0].id


@pytest.mark.integration
async def test_late_worker_cannot_add_partials_after_recovery(database_sessions, monkeypatch):
    monkeypatch.setattr(recovery_result, "SessionLocal", database_sessions)
    monkeypatch.setattr(chat_stream, "SessionLocal", database_sessions)
    monkeypatch.setattr("app.services.turns.service._publish_after_commit", lambda *_: None)
    async with database_sessions() as db:
        user = User(role=UserRole.ADMIN)
        db.add(user)
        await db.flush()
        chat = Chat(user_id=user.id, source=ChatSource.WEB)
        db.add(chat)
        await db.flush()
        msg = Message(chat_id=chat.id, role=MessageRole.USER, text="request")
        db.add(msg)
        await db.flush()
        turn = await recovery.turn_service.create_starting(
            db,
            TurnCreate(
                chat_id=chat.id,
                user_id=user.id,
                user_message_id=msg.id,
                sidecar=SidecarName.ADMIN,
            ),
        )
        await recovery.turn_service.mark_running(db, turn.id, "thread", "turn")
        await db.commit()
    snapshot = CodexTurnSnapshot(
        id="turn",
        status="completed",
        items=[{"type": "agentMessage", "text": "full answer", "phase": "final_answer"}],
    )
    assert await recovery_result.persist_recovered_turn(turn.id, snapshot)

    late_segment = await chat_stream._persist_assistant_turn(
        chat.id, user.id, "late segment", [], [], partial=True, turn_id=turn.id
    )
    assert late_segment is None

    async with database_sessions() as db:
        stray = Message(
            chat_id=chat.id,
            role=MessageRole.ASSISTANT,
            text="stray",
            meta={"partial": True, "turn_id": turn.id},
        )
        db.add(stray)
        await db.commit()
    replay = await chat_stream._finalize_turn_persist(
        chat.id,
        user.id,
        "late",
        [],
        [],
        notices=[],
        client_id=None,
        turn_id=turn.id,
        partial_msg_ids=[],
    )
    assert replay is not None and replay.text == "full answer"
    async with database_sessions() as db:
        texts = (
            await db.scalars(
                select(Message.text).where(
                    Message.chat_id == chat.id, Message.role == MessageRole.ASSISTANT
                )
            )
        ).all()
        assert texts == ["full answer"]
