"""`TurnLauncher.prepare`: what the message keeps and what Codex is sent."""

from unittest.mock import create_autospec

from taskiq import AsyncBroker, AsyncTaskiqDecoratedTask

from app.models import User, UserRole
from app.services.codex.review import REVIEW_META_KEY, ReviewKind, ReviewTarget
from app.services.codex.sidecar import SidecarName
from app.services.turns.attachments import ResolvedUploads
from app.services.turns.launch import PreparedTurn, TurnLauncher
from app.services.voice_calls.lock import CallLock


def _launcher() -> TurnLauncher:
    task = create_autospec(AsyncTaskiqDecoratedTask, instance=True)
    broker = create_autospec(AsyncBroker, instance=True)
    return TurnLauncher(task, lambda: broker, create_autospec(CallLock, instance=True))


async def test_a_review_is_named_on_the_message_and_never_steers_a_running_turn() -> None:
    target = ReviewTarget(kind=ReviewKind.UNCOMMITTED)
    admin = User(id=1, role=UserRole.ADMIN, email="admin@example.com")

    prepared = await _launcher().prepare(
        chat_id=7, user=admin, text="", upload_ids=[], client_id="c1", review=target
    )

    assert prepared.text == "Review the uncommitted changes"
    assert prepared.message_meta() == {
        REVIEW_META_KEY: {"kind": "uncommittedChanges", "branch": "", "sha": "", "instructions": ""}
    }
    assert prepared.sidecar is SidecarName.ADMIN
    assert not prepared.steerable


def test_file_places_go_to_codex_and_stay_out_of_the_saved_message() -> None:
    uploads = ResolvedUploads(
        image_urls=(), image_ids=(), audio_ids=(), file_paths=("uploads/a.txt",), file_ids=(9,)
    )
    prepared = PreparedTurn(
        chat_id=7,
        user_id=1,
        text="summarise it",
        uploads=uploads,
        sidecar=SidecarName.ADMIN,
        client_id=None,
    )

    assert prepared.text == "summarise it"
    assert prepared.prompt == (
        "summarise it\n\nAttached files:\n- `/home/codex/workspace/uploads/a.txt`"
    )
