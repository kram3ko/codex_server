"""`TgReview`: what `/review` asks Codex to look at."""

from datetime import UTC, datetime
from unittest.mock import create_autospec

import pytest
from aiogram.types import Message

from app.services.codex.review import ReviewKind, ReviewTarget
from app.tg.review import TgReview
from app.tg.turns import TgTurns


def _command() -> Message:
    return Message.model_validate(
        {
            "message_id": 1,
            "date": datetime.now(UTC),
            "chat": {"id": 123, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Test"},
            "text": "/review",
        }
    )


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ("3eb5ebec9", ReviewTarget(kind=ReviewKind.COMMIT, sha="3eb5ebec9")),
        ("develop", ReviewTarget(kind=ReviewKind.BASE_BRANCH, branch="develop")),
        (
            "check the error handling",
            ReviewTarget(kind=ReviewKind.CUSTOM, instructions="check the error handling"),
        ),
    ],
)
async def test_what_follows_the_command_names_what_is_reviewed(args, expected):
    turns = create_autospec(TgTurns, instance=True)
    message = _command()

    await TgReview(turns).on_command(message, args)

    turns.review.assert_awaited_once()
    assert turns.review.await_args.args[2] == expected
