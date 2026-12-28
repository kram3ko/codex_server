"""`VoiceCalls` with Codex, the database and Redis replaced by spec'd mocks."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, create_autospec

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chat, ChatSource, MessageRole, User, UserRole
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.transport import Notification
from app.services.messages.service import MessageService
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock
from app.services.voice_calls.schemas import (
    CallAgent,
    CallAnswer,
    CallEnded,
    CallRole,
    CallTranscript,
)
from app.services.voice_calls.service import (
    CALL_META_KEY,
    ENDED_BY_LIMIT,
    REALTIME_VERSION,
    CallBusy,
    CallNotAllowed,
    VoiceCalls,
)

THREAD = "thread-1"
CHAT_ID = 7
MAX_SECONDS = 60


def _note(method: str, params: dict[str, Any]) -> Notification:
    return Notification(method=method, params=params, turn_id=params.get("turnId"))


A_CALL = [
    _note("thread/realtime/sdp", {"threadId": THREAD, "sdp": "v=0 answer"}),
    _note(
        "thread/realtime/transcript/delta", {"threadId": THREAD, "role": "user", "delta": "Run "}
    ),
    _note(
        "thread/realtime/transcript/done",
        {"threadId": THREAD, "role": "user", "text": "Run the tests"},
    ),
    _note(
        "thread/realtime/item/completed",
        {"threadId": THREAD, "item": {"id": "i1", "type": "turnInputAccepted", "turnId": "turn-9"}},
    ),
    _note(
        "item/completed",
        {
            "threadId": THREAD,
            "turnId": "turn-9",
            "item": {"type": "agentMessage", "text": "All 12 pass."},
        },
    ),
    _note("turn/completed", {"threadId": THREAD, "turn": {"id": "turn-9"}}),
    _note("thread/realtime/closed", {"threadId": THREAD, "reason": None}),
]


class _Fixture:
    def __init__(
        self,
        notes: list[Notification],
        *,
        lock_free: bool = True,
        source: ChatSource = ChatSource.WEB,
    ) -> None:
        self.client = create_autospec(CodexClient, instance=True)
        self.client.ensure_thread.return_value = THREAD

        async def stream() -> AsyncIterator[Notification]:
            for note in notes:
                yield note

        self.client.notifications.side_effect = stream
        self.lock = create_autospec(CallLock, instance=True)
        self.lock.acquire.return_value = lock_free
        self.lock.wait_hang_up.side_effect = asyncio.Event().wait
        self.chats = create_autospec(ChatService, instance=True)
        self.chats.get.return_value = Chat(id=CHAT_ID, user_id=1, source=source)
        self.turns = create_autospec(TurnService, instance=True)
        self.turns.get_active_for_chat.return_value = None
        self.messages = create_autospec(MessageService, instance=True)
        self.db = create_autospec(AsyncSession, instance=True)

    def calls(self) -> VoiceCalls:
        @asynccontextmanager
        async def sessions() -> AsyncIterator[AsyncSession]:
            yield self.db

        @asynccontextmanager
        async def open_client(_chat: int, _user: int, _admin: bool) -> AsyncIterator[CodexClient]:
            yield self.client

        return VoiceCalls(
            sessions, open_client, self.lock, self.chats, self.turns, self.messages, MAX_SECONDS
        )


def _user(
    role: UserRole = UserRole.USER, voice_calls: bool = True, call_voice: str | None = None
) -> User:
    return User(
        id=1, role=role, email="caller@example.com", voice_calls=voice_calls, call_voice=call_voice
    )


async def test_a_call_reports_what_was_said_and_keeps_it_in_the_chat() -> None:
    fixture = _Fixture(A_CALL)

    events = [e async for e in fixture.calls().run(_user(), CHAT_ID, "v=0 offer")]

    assert events == [
        CallAnswer(sdp="v=0 answer"),
        CallTranscript(role=CallRole.USER, text="Run ", done=False),
        CallTranscript(role=CallRole.USER, text="Run the tests", done=True),
        CallAgent(working=True),
        CallAgent(working=False),
        CallEnded(reason="ended"),
    ]
    start = fixture.client.call.await_args_list[0].args
    assert start[1]["version"] == REALTIME_VERSION
    assert start[1]["transport"] == {"type": "webrtc", "sdp": "v=0 offer"}
    saved = [(c.args[2], c.args[3]) for c in fixture.messages.append.await_args_list]
    assert saved == [(MessageRole.USER, "Run the tests"), (MessageRole.ASSISTANT, "All 12 pass.")]
    assert all(
        c.kwargs["meta"] == {CALL_META_KEY: True} for c in fixture.messages.append.await_args_list
    )
    assert fixture.client.call.await_args_list[-1].args[0] == "thread/realtime/stop"
    fixture.lock.release.assert_awaited_once_with(CHAT_ID)


async def test_a_telegram_chat_takes_a_call_and_keeps_what_was_said() -> None:
    fixture = _Fixture(A_CALL, source=ChatSource.TELEGRAM)

    events = [e async for e in fixture.calls().run(_user(), CHAT_ID, "v=0 offer")]

    assert events[-1] == CallEnded(reason="ended")
    saved = [(c.args[2], c.args[3]) for c in fixture.messages.append.await_args_list]
    assert saved == [(MessageRole.USER, "Run the tests"), (MessageRole.ASSISTANT, "All 12 pass.")]


async def test_hanging_up_stops_the_call_and_frees_the_chat() -> None:
    fixture = _Fixture(A_CALL)
    events = fixture.calls().run(_user(), CHAT_ID, "v=0 offer")

    assert await anext(events) == CallAnswer(sdp="v=0 answer")
    await events.aclose()

    assert fixture.client.call.await_args_list[-1].args[0] == "thread/realtime/stop"
    fixture.lock.release.assert_awaited_once_with(CHAT_ID)


async def test_only_a_granted_user_or_an_administrator_may_call() -> None:
    fixture = _Fixture(A_CALL)

    with pytest.raises(CallNotAllowed):
        await anext(fixture.calls().run(_user(voice_calls=False), CHAT_ID, "v=0"))
    admin_events = [
        e async for e in fixture.calls().run(_user(UserRole.ADMIN, False), CHAT_ID, "v=0")
    ]

    assert admin_events[0] == CallAnswer(sdp="v=0 answer")


async def test_a_chat_with_a_call_on_takes_no_second_one() -> None:
    fixture = _Fixture(A_CALL, lock_free=False)

    with pytest.raises(CallBusy):
        await anext(fixture.calls().run(_user(), CHAT_ID, "v=0"))

    fixture.client.call.assert_not_awaited()
    fixture.lock.release.assert_not_awaited()


async def test_a_call_past_its_time_ends() -> None:
    fixture = _Fixture([])
    never = MagicMock()

    async def silent() -> AsyncIterator[Notification]:
        await AsyncMock(side_effect=TimeoutError)()
        yield never

    fixture.client.notifications.side_effect = silent

    events = [e async for e in fixture.calls().run(_user(), CHAT_ID, "v=0")]

    assert events == [CallEnded(reason=ENDED_BY_LIMIT)]


async def test_a_sentence_cut_short_by_hanging_up_is_kept() -> None:
    fixture = _Fixture(
        [
            _note("thread/realtime/sdp", {"threadId": THREAD, "sdp": "v=0 answer"}),
            _note(
                "thread/realtime/transcript/delta",
                {"threadId": THREAD, "role": "assistant", "delta": "Banana, and"},
            ),
        ]
    )
    events = fixture.calls().run(_user(), CHAT_ID, "v=0")

    await anext(events)
    await anext(events)
    await events.aclose()

    saved = [(c.args[2], c.args[3]) for c in fixture.messages.append.await_args_list]
    assert saved == [(MessageRole.ASSISTANT, "Banana, and")]


async def test_hanging_up_through_the_server_reaches_the_call() -> None:
    fixture = _Fixture(A_CALL)

    await fixture.calls().end(_user(), CHAT_ID)

    fixture.lock.hang_up.assert_awaited_once_with(CHAT_ID)


async def test_the_callers_voice_is_set_on_the_account_before_the_call_starts() -> None:
    fixture = _Fixture(A_CALL)

    [e async for e in fixture.calls().run(_user(call_voice="ivy"), CHAT_ID, "v=0")]

    methods = [c.args[0] for c in fixture.client.call.await_args_list]
    assert methods[:2] == ["account/voiceSettings/write", "thread/realtime/start"]
    assert fixture.client.call.await_args_list[0].args[1] == {"voice": "ivy"}
