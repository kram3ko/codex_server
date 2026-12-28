"""Типізовані ChatEvent'и між Codex client'ом і WebSocket-handler'ом.

Pydantic v2 — JSON Schema генерується із самих типів, wire-frame документований.
Серіалізація — orjson, bytes-native.
"""

from collections.abc import Mapping
from enum import StrEnum
from typing import Any, ClassVar, TypedDict, cast

import orjson
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ToolCallRecord(TypedDict):
    """Згорнутий tool-call для `messages.meta.calls` (mirror `ToolCallEvent.{name, args}`)."""

    name: str
    args: dict[str, Any]


class NoticeRecord(TypedDict):
    """A notice kept with the reply in `messages.meta.notices`."""

    kind: str
    text: str


class AttachmentKind(StrEnum):
    IMAGE = "image"
    AUDIO = "audio"
    FILE = "file"


class _Frame(BaseModel):
    """Базовий frozen-frame: усі ChatEvent наслідують і несуть дискриминатор."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    type_tag: ClassVar[str]


class Attachment(_Frame):
    """Один файл/медіа-артефакт, що його тулза прислала разом з результатом."""

    type_tag: ClassVar[str] = "attachment"
    kind: AttachmentKind = Field(description="Тип контенту: image / audio / file.")
    upload_id: int | None = Field(default=None, gt=0)
    source: str = Field(description="URL або локальний шлях під довіреним коренем.")
    caption: str = Field(default="", description="Caption або alt-текст (порожній — без підпису).")


class TokenEvent(_Frame):
    type_tag: ClassVar[str] = "token"
    delta: str = Field(description="Інкрементальний шматок agentMessage стріму.")


class ToolCallEvent(_Frame):
    type_tag: ClassVar[str] = "tool_call"
    name: str = Field(description="Ім'я тулзи (Codex builtin label чи toolName).")
    args: dict[str, Any] = Field(description="Аргументи виклику як отримано від Codex.")


class ToolError(BaseModel):
    """Структурована помилка tool-call.

    Codex шле `error` як string (builtin-тулзи) або dict (MCP — наприклад
    `{"message": "user rejected", "code": "user_rejected"}`). Зводимо в єдину
    модель з обов'язковим `message` і опційним machine-readable `code`.
    """

    model_config = ConfigDict(frozen=True)

    message: str = Field(description="Людинозрозумілий опис помилки.")
    code: str | None = Field(default=None, description="Стабільний код (для UI/розгалуження).")


class ToolResultEvent(_Frame):
    type_tag: ClassVar[str] = "tool_result"
    name: str = Field(description="Ім'я тулзи, результат якої прийшов.")
    text: str = Field(default="", description="Текстовий вивід тулзи (stdout, опис тощо).")
    attachments: tuple[Attachment, ...] = Field(
        default=(), description="Файли/медіа, що їх тулза вкладає у результат."
    )
    error: ToolError | None = Field(default=None, description="Помилка тулзи, якщо була.")

    @field_validator("error", mode="before")
    @classmethod
    def _coerce_error(cls, raw: Any) -> Any:
        # Builtin-тулзи шлють plain string → wrap у ToolError(message=...).
        # MCP шле dict → pydantic сам збере ToolError. None/empty → None.
        if raw is None or raw == "":
            return None
        if isinstance(raw, str):
            return {"message": raw}
        return raw


class ReasoningEvent(_Frame):
    type_tag: ClassVar[str] = "reasoning"
    delta: str = Field(description="Шматок підсумку міркувань моделі.")


class PlanStepStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "inProgress"
    COMPLETED = "completed"


class PlanStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    step: str
    status: PlanStepStatus


class PlanEvent(_Frame):
    type_tag: ClassVar[str] = "plan"
    steps: tuple[PlanStep, ...] = Field(description="План цілком; кожен event замінює попередній.")
    explanation: str = Field(default="", description="Пояснення моделі до плану.")


class OutputEvent(_Frame):
    type_tag: ClassVar[str] = "output"
    delta: str = Field(description="Шматок виводу shell-команди, що зараз виконується.")
    command_id: str = Field(description="Codex item id команди; новий id — нова команда.")


class DiffEvent(_Frame):
    type_tag: ClassVar[str] = "diff"
    diff: str = Field(description="Усі зміни файлів за turn одним unified diff.")
    truncated: bool = Field(default=False, description="Diff обрізано до початку.")


class AgentQuestion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str
    options: tuple[str, ...] = ()


class QuestionEvent(_Frame):
    """The agent asked the user and waits; the answer joins the running turn."""

    type_tag: ClassVar[str] = "question"
    questions: tuple[AgentQuestion, ...]


class NoticeKind(StrEnum):
    COMPACTED = "compacted"
    REROUTED = "rerouted"
    WARNING = "warning"


class NoticeEvent(_Frame):
    """Something Codex said about the turn besides the reply."""

    type_tag: ClassVar[str] = "notice"
    kind: NoticeKind
    text: str = Field(default="", description="What to show; empty for a compaction.")


class DoneEvent(_Frame):
    type_tag: ClassVar[str] = "done"
    final_text: str = Field(description="Фінальний agentMessage після завершення турну.")


class ErrorEvent(_Frame):
    type_tag: ClassVar[str] = "error"
    code: str = Field(description="Стабільний machine-readable код (наприклад, 'codex_error').")
    detail: str | None = Field(default=None, description="Людинозрозумілий опис помилки.")


ChatEvent = (
    TokenEvent
    | ToolCallEvent
    | ToolResultEvent
    | ReasoningEvent
    | PlanEvent
    | OutputEvent
    | DiffEvent
    | QuestionEvent
    | NoticeEvent
    | DoneEvent
    | ErrorEvent
)


_TAG_TO_CLS: dict[str, type[_Frame]] = {
    cls.type_tag: cls
    for cls in (
        TokenEvent,
        ToolCallEvent,
        ToolResultEvent,
        ReasoningEvent,
        PlanEvent,
        OutputEvent,
        DiffEvent,
        QuestionEvent,
        NoticeEvent,
        DoneEvent,
        ErrorEvent,
    )
}


def event_to_frame(event: ChatEvent) -> dict[str, Any]:
    """Дискриминатор `type` + плоский dump."""
    return {"type": event.type_tag, **event.model_dump(mode="json")}


def event_to_bytes(event: ChatEvent) -> bytes:
    """Hot-path серіалізатор для bus / WS."""
    return orjson.dumps(event_to_frame(event))


def frame_to_event(frame: Mapping[str, Any]) -> ChatEvent:
    cls = _TAG_TO_CLS[frame["type"]]
    payload = {k: v for k, v in frame.items() if k != "type"}
    return cast(ChatEvent, cls.model_validate(payload))


def bytes_to_event(raw: bytes | str) -> ChatEvent:
    return frame_to_event(orjson.loads(raw))
