"""`TurnLauncher.prepare` for a review: the message names it and carries the target."""

from unittest.mock import create_autospec

from taskiq import AsyncBroker, AsyncTaskiqDecoratedTask

from app.models import User, UserRole
from app.services.codex.review import REVIEW_META_KEY, ReviewKind, ReviewTarget
from app.services.codex.sidecar import SidecarName
from app.services.turns.launch import TurnLauncher


def _launcher() -> TurnLauncher:
    task = create_autospec(AsyncTaskiqDecoratedTask, instance=True)
    broker = create_autospec(AsyncBroker, instance=True)
    return TurnLauncher(task, lambda: broker)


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
