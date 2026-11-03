from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CodexTurnStatus(StrEnum):
    IN_PROGRESS = "inProgress"
    COMPLETED = "completed"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class CodexTurnSnapshot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    status: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    error: dict[str, Any] | None = None
