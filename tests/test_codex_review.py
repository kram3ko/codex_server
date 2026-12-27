"""`ReviewTarget` — what Codex is asked to review and how the chat names it."""

import pytest
from pydantic import ValidationError

from app.services.codex.review import REVIEW_META_KEY, ReviewKind, ReviewTarget


@pytest.mark.parametrize(
    ("target", "codex", "label"),
    [
        (
            ReviewTarget(kind=ReviewKind.UNCOMMITTED),
            {"type": "uncommittedChanges"},
            "Review the uncommitted changes",
        ),
        (
            ReviewTarget(kind=ReviewKind.BASE_BRANCH, branch="main"),
            {"type": "baseBranch", "branch": "main"},
            "Review the changes against main",
        ),
        (
            ReviewTarget(kind=ReviewKind.COMMIT, sha="0123456789abcdef"),
            {"type": "commit", "sha": "0123456789abcdef"},
            "Review commit 0123456",
        ),
        (
            ReviewTarget(kind=ReviewKind.CUSTOM, instructions="look for races"),
            {"type": "custom", "instructions": "look for races"},
            "Review: look for races",
        ),
    ],
)
def test_each_kind_names_its_target(target: ReviewTarget, codex: dict, label: str) -> None:
    assert target.codex_target() == codex
    assert target.label() == label


@pytest.mark.parametrize("kind", [ReviewKind.BASE_BRANCH, ReviewKind.COMMIT, ReviewKind.CUSTOM])
def test_a_kind_needs_its_subject(kind: ReviewKind) -> None:
    with pytest.raises(ValidationError):
        ReviewTarget(kind=kind)


def test_the_target_comes_back_from_the_stored_message() -> None:
    target = ReviewTarget(kind=ReviewKind.COMMIT, sha="abc1234")
    meta = {REVIEW_META_KEY: target.model_dump(mode="json"), "client_id": "x"}

    assert ReviewTarget.from_meta(meta) == target
    assert ReviewTarget.from_meta({"client_id": "x"}) is None
    assert ReviewTarget.from_meta(None) is None
