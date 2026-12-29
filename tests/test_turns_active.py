"""`ActiveTurns.offer`: a message sent while the chat may have a turn running."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, create_autospec

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TurnStatus
from app.services.codex.sidecar import SidecarName
from app.services.message_queue.service import MessageQueueService
from app.services.messages.service import MessageService
from app.services.turns import active as active_module
from app.services.turns.active import ActiveTurns, Offered
from app.services.turns.attachments import NO_UPLOADS, ResolvedUploads
from app.services.turns.launch import PreparedTurn, Quote, TurnContext
from app.services.turns.schemas import TurnRow
from app.services.turns.service import TurnService

CHAT_ID = 7
NOW = datetime.now(UTC)


def _running() -> TurnRow:
    return TurnRow(
        id=1,
        chat_id=CHAT_ID,
        user_id=1,
        user_message_id=10,
        assistant_message_id=None,
        status=TurnStatus.RUNNING,
        codex_thread_id="thread",
        codex_turn_id="codex-turn",
        sidecar=SidecarName.ADMIN,
        stream_key="turn:1:events",
        error_code=None,
        error_detail=None,
        last_event_id=None,
        heartbeat_at=NOW,
        completed_at=None,
        created_at=NOW,
        updated_at=NOW,
    )


QUOTE = Quote(text="earlier reply", source_message_id=19)


def _prepared(uploads: ResolvedUploads = NO_UPLOADS) -> PreparedTurn:
    return PreparedTurn(
        chat_id=CHAT_ID,
        user_id=1,
        text="also check the tests",
        uploads=uploads,
        sidecar=SidecarName.ADMIN,
        client_id=None,
        quote=QUOTE,
        origin_message_id=20,
    )


class _Setup:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, running: TurnRow | None) -> None:
        self.turns = create_autospec(TurnService, instance=True)
        self.turns.get_active_for_chat.return_value = running
        self.messages = create_autospec(MessageService, instance=True)
        self.queue = create_autospec(MessageQueueService, instance=True)
        self.send_next = AsyncMock()
        self.steer = AsyncMock(return_value=True)
        monkeypatch.setattr(active_module, "reconcile_if_stale", AsyncMock(return_value=False))
        monkeypatch.setattr(active_module.lease, "exists", AsyncMock(return_value=True))
        monkeypatch.setattr(active_module.codex_remote, "send_steer_by_ids", self.steer)
        monkeypatch.setattr(active_module.codex_remote, "bump_steer_count", AsyncMock())

        @asynccontextmanager
        async def sessions():
            yield create_autospec(AsyncSession, instance=True)

        self.active = ActiveTurns(self.turns, self.messages, self.queue, sessions, self.send_next)


async def test_nothing_running_leaves_the_turn_to_the_caller(monkeypatch):
    setup = _Setup(monkeypatch, running=None)

    assert await setup.active.offer(_prepared(), []) is Offered.IDLE
    setup.steer.assert_not_called()
    setup.queue.add.assert_not_called()


async def test_text_joins_the_running_turn_and_is_kept_as_steered(monkeypatch):
    setup = _Setup(monkeypatch, running=_running())

    assert await setup.active.offer(_prepared(), []) is Offered.STEERED
    setup.steer.assert_awaited_once()
    assert setup.messages.append.call_args.kwargs["meta"] == {
        "steered": True,
        "quoted_text": "earlier reply",
        "reply_to_message_id": 19,
        "origin_message_id": 20,
    }
    setup.queue.add.assert_not_called()


async def test_text_codex_does_not_take_waits_in_the_queue(monkeypatch):
    setup = _Setup(monkeypatch, running=_running())
    setup.steer.return_value = False

    assert await setup.active.offer(_prepared(), []) is Offered.QUEUED
    setup.queue.add.assert_awaited_once()
    assert TurnContext.from_meta(setup.queue.add.call_args.kwargs["meta"]) == TurnContext(
        quote=QUOTE, origin_message_id=20
    )
    setup.messages.append.assert_not_called()
    setup.send_next.assert_not_called()


async def test_files_never_steer_and_wait_in_the_queue(monkeypatch):
    setup = _Setup(monkeypatch, running=_running())
    uploads = ResolvedUploads(
        image_urls=("https://x/a.png",), image_ids=(3,), audio_ids=(), file_paths=(), file_ids=()
    )

    assert await setup.active.offer(_prepared(uploads), [3]) is Offered.QUEUED
    setup.steer.assert_not_called()
    assert setup.queue.add.call_args.kwargs["upload_ids"] == [3]


async def test_a_message_queued_as_the_chat_goes_idle_is_sent_at_once(monkeypatch):
    setup = _Setup(monkeypatch, running=None)

    await setup.active.enqueue(CHAT_ID, 1, "next", [])

    setup.send_next.assert_awaited_once_with(CHAT_ID)
