"""Codex's built-in code review, run as a turn of the chat it was asked in."""

from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, model_validator

REVIEW_META_KEY = "review"
SHORT_SHA_CHARS = 7


class ReviewKind(StrEnum):
    UNCOMMITTED = "uncommittedChanges"
    BASE_BRANCH = "baseBranch"
    COMMIT = "commit"
    CUSTOM = "custom"


# What each kind needs besides itself.
_FIELD_OF = {
    ReviewKind.BASE_BRANCH: "branch",
    ReviewKind.COMMIT: "sha",
    ReviewKind.CUSTOM: "instructions",
}


class ReviewTarget(BaseModel):
    """What to review; stored on the user's message, which is how the worker learns of it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: ReviewKind
    branch: str = ""
    sha: str = ""
    instructions: str = ""

    @model_validator(mode="after")
    def _has_what_the_kind_needs(self) -> Self:
        field = _FIELD_OF.get(self.kind)
        if field is not None and not getattr(self, field).strip():
            raise ValueError(f"a {self.kind} review needs its {field}")
        return self

    def codex_target(self) -> dict[str, Any]:
        match self.kind:
            case ReviewKind.UNCOMMITTED:
                return {"type": self.kind}
            case ReviewKind.BASE_BRANCH:
                return {"type": self.kind, "branch": self.branch}
            case ReviewKind.COMMIT:
                return {"type": self.kind, "sha": self.sha}
            case ReviewKind.CUSTOM:
                return {"type": self.kind, "instructions": self.instructions}

    def label(self) -> str:
        """The user's message as the chat shows it."""
        match self.kind:
            case ReviewKind.UNCOMMITTED:
                return "Review the uncommitted changes"
            case ReviewKind.BASE_BRANCH:
                return f"Review the changes against {self.branch}"
            case ReviewKind.COMMIT:
                return f"Review commit {self.sha[:SHORT_SHA_CHARS]}"
            case ReviewKind.CUSTOM:
                return f"Review: {self.instructions}"

    @classmethod
    def from_meta(cls, meta: dict[str, Any] | None) -> Self | None:
        stored = (meta or {}).get(REVIEW_META_KEY)
        return cls.model_validate(stored) if stored else None
