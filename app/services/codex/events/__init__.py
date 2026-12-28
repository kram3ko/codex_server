"""Codex ChatEvent layer — public surface.

- types       — pydantic frame-models + JSON helpers
- translate   — Codex sidecar notification → ChatEvent
- idle        — async-stream idle-timeout wrapper
"""

from app.services.codex.events.idle import iterate_with_idle_timeout
from app.services.codex.events.translate import CodexItem, CodexNotif, translate_notification
from app.services.codex.events.types import (
    AgentQuestion,
    Attachment,
    AttachmentKind,
    ChatEvent,
    DiffEvent,
    DoneEvent,
    ErrorEvent,
    NoticeEvent,
    NoticeKind,
    NoticeRecord,
    OutputEvent,
    PlanEvent,
    PlanStep,
    PlanStepStatus,
    QuestionEvent,
    ReasoningEvent,
    TokenEvent,
    ToolCallEvent,
    ToolCallRecord,
    ToolResultEvent,
    bytes_to_event,
    event_to_bytes,
    event_to_frame,
    frame_to_event,
)

__all__ = [
    "AgentQuestion",
    "Attachment",
    "AttachmentKind",
    "ChatEvent",
    "CodexItem",
    "CodexNotif",
    "DiffEvent",
    "DoneEvent",
    "ErrorEvent",
    "NoticeEvent",
    "NoticeKind",
    "NoticeRecord",
    "OutputEvent",
    "PlanEvent",
    "PlanStep",
    "PlanStepStatus",
    "QuestionEvent",
    "ReasoningEvent",
    "TokenEvent",
    "ToolCallEvent",
    "ToolCallRecord",
    "ToolResultEvent",
    "bytes_to_event",
    "event_to_bytes",
    "event_to_frame",
    "frame_to_event",
    "iterate_with_idle_timeout",
    "translate_notification",
]
