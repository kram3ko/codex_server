"""`ChatBranching` against a real database, with Codex replaced by a recording client."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import create_autospec

import pytest
from sqlalchemy import select

from app.models import Chat, ChatSource, Message, MessageRole, Turn, TurnStatus, User, UserRole
from app.models.chat import TITLE_MAX_LENGTH
from app.services.chat_branching.service import (
    BRANCH_TITLE_SUFFIX,
    BranchBusy,
    BranchPointInvalid,
    ChatBranching,
)
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock
from app.services.voice_calls.service import CALL_META_KEY

THREAD = "thread-1"
FORKED = "thread-2"


class _Codex:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @asynccontextmanager
    async def open(self, is_admin: bool) -> AsyncIterator[CodexClient]:
        client = create_autospec(CodexClient, instance=True)

        async def call(method: str, params: dict[str, Any]) -> Any:
            self.calls.append((str(method), params))
            return {"thread": {"id": FORKED}}

        client.call.side_effect = call
        yield client


class _Chat:
    """A chat with two finished turns: question, answer, question, answer."""

    def __init__(self, user: User, chat: Chat, messages: list[Message]) -> None:
        self.user = user
        self.chat = chat
        self.messages = messages


async def _seed(db, *, thread: str | None = THREAD) -> _Chat:
    user = User(role=UserRole.ADMIN, email="branch@example.com")
    db.add(user)
    await db.flush()
    chat = Chat(user_id=user.id, source=ChatSource.WEB, title="Plans", codex_thread_id=thread)
    db.add(chat)
    await db.flush()
    messages: list[Message] = []
    for number in (1, 2):
        asked = Message(
            chat_id=chat.id,
            role=MessageRole.USER,
            text=f"question {number}",
            meta={"upload_ids": [number], "audio_upload_ids": [number * 10]},
        )
        db.add(asked)
        await db.flush()
        answered = Message(chat_id=chat.id, role=MessageRole.ASSISTANT, text=f"answer {number}")
        db.add(answered)
        await db.flush()
        messages += [asked, answered]
        db.add(
            Turn(
                chat_id=chat.id,
                user_id=user.id,
                user_message_id=asked.id,
                assistant_message_id=answered.id,
                status=TurnStatus.COMPLETED,
                codex_thread_id=THREAD,
                codex_turn_id=f"turn-{number}",
                stream_key=f"turn:{number}",
                heartbeat_at=datetime.now(UTC),
            )
        )
    await db.commit()
    return _Chat(user, chat, messages)


def _branching(database_sessions, codex: _Codex, *, in_call: bool = False) -> ChatBranching:
    calls = create_autospec(CallLock, instance=True)
    calls.held.return_value = in_call
    return ChatBranching(database_sessions, codex.open, ChatService(), TurnService(), calls)


async def test_a_branch_carries_the_messages_and_forks_the_codex_thread(database_sessions) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db)
    first_answer = seeded.messages[1]

    branch = await _branching(database_sessions, codex).fork(
        seeded.user, seeded.chat.id, first_answer.id
    )

    assert codex.calls == [("thread/fork", {"threadId": THREAD, "lastTurnId": "turn-1"})]
    assert branch.codex_thread_id == FORKED
    assert branch.title == "Plans" + BRANCH_TITLE_SUFFIX
    async with database_sessions() as db:
        texts = (
            await db.scalars(
                select(Message.text).where(Message.chat_id == branch.id).order_by(Message.id)
            )
        ).all()
    assert texts == ["question 1", "answer 1"]


async def test_a_branch_from_a_question_starts_a_new_thread(database_sessions) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db)

    branch = await _branching(database_sessions, codex).fork(
        seeded.user, seeded.chat.id, seeded.messages[2].id
    )

    assert codex.calls == []
    assert branch.codex_thread_id is None


async def test_a_branch_from_inside_a_reply_starts_a_new_thread(database_sessions) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db)
        db.add(Message(chat_id=seeded.chat.id, role=MessageRole.ASSISTANT, text="answer 2, more"))
        await db.commit()

    branch = await _branching(database_sessions, codex).fork(
        seeded.user, seeded.chat.id, seeded.messages[3].id
    )

    assert codex.calls == []
    assert branch.codex_thread_id is None


async def test_a_branch_from_a_voice_call_after_a_reply_starts_a_new_thread(
    database_sessions,
) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db)
        for role, text in ((MessageRole.USER, "spoken"), (MessageRole.ASSISTANT, "said back")):
            db.add(Message(chat_id=seeded.chat.id, role=role, text=text, meta={CALL_META_KEY: 1}))
            await db.flush()
        said_back = (await db.scalars(select(Message).where(Message.text == "said back"))).one()
        await db.commit()

    branch = await _branching(database_sessions, codex).fork(
        seeded.user, seeded.chat.id, said_back.id
    )

    assert codex.calls == []
    assert branch.codex_thread_id is None


async def test_a_forked_branch_hears_its_projects_before_its_first_turn(
    database_sessions,
) -> None:
    async with database_sessions() as db:
        seeded = await _seed(db)
        seeded.chat.project = "checker-backend"
        seeded.chat.related_projects = ["checker-frontend"]
        await db.commit()

    branch = await _branching(database_sessions, _Codex()).fork(
        seeded.user, seeded.chat.id, seeded.messages[1].id
    )

    assert (branch.project, branch.related_projects) == ("checker-backend", ["checker-frontend"])
    assert branch.projects_changed is True


async def test_a_branch_of_a_long_title_stays_within_the_title_limit(database_sessions) -> None:
    async with database_sessions() as db:
        seeded = await _seed(db)
        seeded.chat.title = "x" * TITLE_MAX_LENGTH
        await db.commit()

    branch = await _branching(database_sessions, _Codex()).fork(
        seeded.user, seeded.chat.id, seeded.messages[1].id
    )

    assert branch.title is not None
    assert len(branch.title) == TITLE_MAX_LENGTH
    assert branch.title.endswith(BRANCH_TITLE_SUFFIX)


async def test_a_chat_whose_thread_was_replaced_branches_without_codex(database_sessions) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db, thread="a-newer-thread")

    branch = await _branching(database_sessions, codex).fork(
        seeded.user, seeded.chat.id, seeded.messages[3].id
    )

    assert codex.calls == []
    assert branch.codex_thread_id is None


async def test_going_back_removes_the_message_and_what_followed(database_sessions) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db)
    second_question = seeded.messages[2]

    reverted = await _branching(database_sessions, codex).revert(
        seeded.user, seeded.chat.id, second_question.id
    )

    assert (reverted.text, reverted.upload_ids, reverted.audio_upload_ids) == (
        "question 2",
        (2,),
        (20,),
    )
    assert codex.calls == [("thread/revert", {"threadId": THREAD, "beforeTurnId": "turn-2"})]
    async with database_sessions() as db:
        left = (
            await db.scalars(select(Message.text).where(Message.chat_id == seeded.chat.id))
        ).all()
        turns = (
            await db.scalars(select(Turn.codex_turn_id).where(Turn.chat_id == seeded.chat.id))
        ).all()
        chat = await db.get(Chat, seeded.chat.id)
    assert sorted(left) == ["answer 1", "question 1"]
    assert turns == ["turn-1"]
    assert chat is not None and chat.codex_thread_id == THREAD


async def test_a_chat_only_goes_back_to_a_users_message(database_sessions) -> None:
    async with database_sessions() as db:
        seeded = await _seed(db)

    with pytest.raises(BranchPointInvalid):
        await _branching(database_sessions, _Codex()).revert(
            seeded.user, seeded.chat.id, seeded.messages[1].id
        )


async def test_nothing_changes_under_a_running_turn(database_sessions) -> None:
    async with database_sessions() as db:
        seeded = await _seed(db)
        db.add(
            Turn(
                chat_id=seeded.chat.id,
                user_id=seeded.user.id,
                user_message_id=seeded.messages[2].id,
                status=TurnStatus.RUNNING,
                stream_key="turn:running",
                heartbeat_at=datetime.now(UTC),
            )
        )
        await db.commit()

    with pytest.raises(BranchBusy):
        await _branching(database_sessions, _Codex()).revert(
            seeded.user, seeded.chat.id, seeded.messages[2].id
        )


async def test_nothing_changes_during_a_voice_call(database_sessions) -> None:
    async with database_sessions() as db:
        seeded = await _seed(db)

    with pytest.raises(BranchBusy):
        await _branching(database_sessions, _Codex(), in_call=True).revert(
            seeded.user, seeded.chat.id, seeded.messages[2].id
        )


async def test_going_back_past_a_replaced_thread_lets_the_next_turn_start_a_new_one(
    database_sessions,
) -> None:
    codex = _Codex()
    async with database_sessions() as db:
        seeded = await _seed(db, thread="a-newer-thread")

    await _branching(database_sessions, codex).revert(
        seeded.user, seeded.chat.id, seeded.messages[2].id
    )

    assert codex.calls == []
    async with database_sessions() as db:
        chat = await db.get(Chat, seeded.chat.id)
    assert chat is not None and chat.codex_thread_id is None
