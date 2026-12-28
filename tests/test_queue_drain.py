"""`QueueDrain` — which queued message becomes a turn, and when it stays put."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.models import QueuedMessage, TurnStatus, User, UserRole
from app.services import rate_limit
from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.sidecar import SidecarName
from app.services.codex_usage.limit import UsageLimits
from app.services.message_queue.drain import QueueDrain, SendOutcome
from app.services.message_queue.service import MessageQueueService
from app.services.runtime_settings.schemas import UserKind
from app.services.turns.attachments import UploadMissing
from app.services.turns.launch import ChatInCall, EnqueueFailed, TurnLauncher
from app.services.turns.service import TurnService
from app.services.users.service import UserService

CHAT_ID = 7
TURN_ID = 31
RESET = datetime(2026, 12, 28, 22, 23, tzinfo=UTC)


class _Session:
    def __init__(self) -> None:
        self.commit = AsyncMock()

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Parts:
    def __init__(
        self, queued: QueuedMessage | None, *, active: bool = False, limited: bool = False
    ) -> None:
        self.session = _Session()
        self.queue = create_autospec(MessageQueueService, instance=True)
        self.queue.take_next.return_value = queued
        self.launcher = create_autospec(TurnLauncher, instance=True)
        self.launcher.create.return_value = SimpleNamespace(id=TURN_ID)
        self.turns = create_autospec(TurnService, instance=True)
        self.turns.get_active_for_chat.return_value = SimpleNamespace(id=1) if active else None
        self.users = create_autospec(UserService, instance=True)
        self.users.get.return_value = User(id=3, role=UserRole.ADMIN, email="owner@example.com")
        self.limits = create_autospec(UsageLimits, instance=True)
        self.limits.held_back.return_value = limited
        self.limit_hit = AsyncMock(return_value=RESET)
        self.drain = QueueDrain(
            self.queue,
            self.launcher,
            self.turns,
            self.users,
            lambda: self.session,
            self.limits,
            self.limit_hit,
        )

    def ended_with(self, status: TurnStatus, error_code: str | None = None) -> None:
        self.turns.get_by_id.return_value = SimpleNamespace(
            chat_id=CHAT_ID, status=status, error_code=error_code, sidecar="admin"
        )


def _queued(text: str = "next step", upload_ids: list[int] | None = None) -> QueuedMessage:
    return QueuedMessage(id=5, chat_id=CHAT_ID, user_id=3, text=text, upload_ids=upload_ids or [])


async def test_a_finished_reply_sends_the_next_queued_message() -> None:
    parts = _Parts(_queued(upload_ids=[11]))
    parts.ended_with(TurnStatus.COMPLETED)

    await parts.drain.after_turn(TURN_ID)

    prepare: dict[str, Any] = parts.launcher.prepare.await_args.kwargs
    assert (prepare["chat_id"], prepare["text"], prepare["upload_ids"]) == (
        CHAT_ID,
        "next step",
        [11],
    )
    parts.session.commit.assert_awaited_once()
    parts.launcher.enqueue.assert_awaited_once_with(TURN_ID, parts.launcher.prepare.return_value)


@pytest.mark.parametrize("status", [TurnStatus.CANCELLED, TurnStatus.FAILED])
async def test_a_stopped_or_failed_reply_leaves_the_queue_waiting(status: TurnStatus) -> None:
    parts = _Parts(_queued())
    parts.ended_with(status)

    await parts.drain.after_turn(TURN_ID)

    parts.queue.take_next.assert_not_awaited()


async def test_nothing_is_taken_while_the_chat_has_a_turn_running() -> None:
    parts = _Parts(_queued(), active=True)

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.REFUSED
    parts.queue.take_next.assert_not_awaited()


async def test_the_message_stays_queued_while_a_voice_call_is_on() -> None:
    parts = _Parts(_queued())
    parts.launcher.create.side_effect = ChatInCall("a voice call is on in this chat")

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.REFUSED
    parts.session.commit.assert_not_awaited()
    parts.launcher.enqueue.assert_not_awaited()


async def test_an_empty_queue_starts_nothing() -> None:
    parts = _Parts(None)

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.EMPTY
    parts.launcher.prepare.assert_not_awaited()


async def test_the_message_stays_queued_when_another_turn_got_there_first() -> None:
    parts = _Parts(_queued())
    parts.launcher.create.return_value = None

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.REFUSED
    parts.session.commit.assert_not_awaited()
    parts.launcher.enqueue.assert_not_awaited()


async def test_a_message_whose_file_is_gone_is_dropped() -> None:
    parts = _Parts(_queued(upload_ids=[11]))
    parts.launcher.prepare.side_effect = UploadMissing(11)

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.REFUSED
    parts.session.commit.assert_awaited_once()
    parts.launcher.create.assert_not_awaited()


async def test_a_user_over_their_limit_keeps_the_message_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parts = _Parts(_queued())
    monkeypatch.setattr(
        rate_limit,
        "reserve_turn",
        AsyncMock(side_effect=rate_limit.RateLimited(UserKind.WEB_USER, "active", 2)),
    )

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.REFUSED
    parts.launcher.prepare.assert_not_awaited()
    parts.session.commit.assert_not_awaited()


async def test_a_job_the_worker_refused_gives_the_turn_slot_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parts = _Parts(_queued())
    parts.launcher.enqueue.side_effect = EnqueueFailed("redis is down")
    release = AsyncMock()
    monkeypatch.setattr(rate_limit, "release_bound_turn", release)

    assert await parts.drain.send_next(CHAT_ID) is SendOutcome.REFUSED
    release.assert_awaited_once_with(TURN_ID)
    # The turn never reached Codex: it goes, and the message returns to its place.
    parts.turns.discard_unsent.assert_awaited_once_with(parts.session, TURN_ID)
    parts.queue.put_back.assert_awaited_once()


async def test_a_spent_codex_limit_holds_the_queue_until_it_resets() -> None:
    parts = _Parts(_queued(), limited=True)

    outcome = await parts.drain.send_next(CHAT_ID)

    assert outcome is SendOutcome.HELD
    parts.launcher.create.assert_not_awaited()
    parts.limits.hold.assert_awaited_once_with(SidecarName.ADMIN, CHAT_ID)


async def test_a_reply_refused_for_the_limit_marks_it_and_holds_the_chat() -> None:
    parts = _Parts(_queued())
    parts.ended_with(TurnStatus.FAILED, CodexErrorCode.USAGE_LIMIT)

    await parts.drain.after_turn(TURN_ID)

    parts.limit_hit.assert_awaited_once_with(SidecarName.ADMIN)
    parts.limits.hold.assert_awaited_once_with(SidecarName.ADMIN, CHAT_ID)
    parts.queue.take_next.assert_not_awaited()
