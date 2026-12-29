import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf import struct_pb2 as _struct_pb2
from codex.v1 import common_pb2 as _common_pb2
from codex.v1 import message_pb2 as _message_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class ChatSource(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    CHAT_SOURCE_UNSPECIFIED: _ClassVar[ChatSource]
    CHAT_SOURCE_WEB: _ClassVar[ChatSource]
    CHAT_SOURCE_TELEGRAM: _ClassVar[ChatSource]

class ReviewKind(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    REVIEW_KIND_UNSPECIFIED: _ClassVar[ReviewKind]
    REVIEW_KIND_UNCOMMITTED: _ClassVar[ReviewKind]
    REVIEW_KIND_BASE_BRANCH: _ClassVar[ReviewKind]
    REVIEW_KIND_COMMIT: _ClassVar[ReviewKind]
    REVIEW_KIND_CUSTOM: _ClassVar[ReviewKind]

class PlanStepStatus(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    PLAN_STEP_STATUS_UNSPECIFIED: _ClassVar[PlanStepStatus]
    PLAN_STEP_STATUS_PENDING: _ClassVar[PlanStepStatus]
    PLAN_STEP_STATUS_IN_PROGRESS: _ClassVar[PlanStepStatus]
    PLAN_STEP_STATUS_COMPLETED: _ClassVar[PlanStepStatus]
CHAT_SOURCE_UNSPECIFIED: ChatSource
CHAT_SOURCE_WEB: ChatSource
CHAT_SOURCE_TELEGRAM: ChatSource
REVIEW_KIND_UNSPECIFIED: ReviewKind
REVIEW_KIND_UNCOMMITTED: ReviewKind
REVIEW_KIND_BASE_BRANCH: ReviewKind
REVIEW_KIND_COMMIT: ReviewKind
REVIEW_KIND_CUSTOM: ReviewKind
PLAN_STEP_STATUS_UNSPECIFIED: PlanStepStatus
PLAN_STEP_STATUS_PENDING: PlanStepStatus
PLAN_STEP_STATUS_IN_PROGRESS: PlanStepStatus
PLAN_STEP_STATUS_COMPLETED: PlanStepStatus

class Chat(_message.Message):
    __slots__ = ("id", "user_id", "source", "tg_chat_id", "codex_thread_id", "title", "created_at", "last_msg_at", "active_turn_id", "pinned_at", "archived_at", "project", "related_projects", "tg_topic_id")
    ID_FIELD_NUMBER: _ClassVar[int]
    USER_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TG_CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    CODEX_THREAD_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    LAST_MSG_AT_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_TURN_ID_FIELD_NUMBER: _ClassVar[int]
    PINNED_AT_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_AT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    RELATED_PROJECTS_FIELD_NUMBER: _ClassVar[int]
    TG_TOPIC_ID_FIELD_NUMBER: _ClassVar[int]
    id: int
    user_id: int
    source: ChatSource
    tg_chat_id: int
    codex_thread_id: str
    title: str
    created_at: _timestamp_pb2.Timestamp
    last_msg_at: _timestamp_pb2.Timestamp
    active_turn_id: int
    pinned_at: _timestamp_pb2.Timestamp
    archived_at: _timestamp_pb2.Timestamp
    project: str
    related_projects: _containers.RepeatedScalarFieldContainer[str]
    tg_topic_id: int
    def __init__(self, id: _Optional[int] = ..., user_id: _Optional[int] = ..., source: _Optional[_Union[ChatSource, str]] = ..., tg_chat_id: _Optional[int] = ..., codex_thread_id: _Optional[str] = ..., title: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., last_msg_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., active_turn_id: _Optional[int] = ..., pinned_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., archived_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., project: _Optional[str] = ..., related_projects: _Optional[_Iterable[str]] = ..., tg_topic_id: _Optional[int] = ...) -> None: ...

class ListChatsRequest(_message.Message):
    __slots__ = ("pagination", "archived")
    PAGINATION_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_FIELD_NUMBER: _ClassVar[int]
    pagination: _common_pb2.Pagination
    archived: bool
    def __init__(self, pagination: _Optional[_Union[_common_pb2.Pagination, _Mapping]] = ..., archived: _Optional[bool] = ...) -> None: ...

class SetChatPinnedRequest(_message.Message):
    __slots__ = ("chat_id", "pinned")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    PINNED_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    pinned: bool
    def __init__(self, chat_id: _Optional[int] = ..., pinned: _Optional[bool] = ...) -> None: ...

class ListProjectsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ListProjectsResponse(_message.Message):
    __slots__ = ("projects",)
    PROJECTS_FIELD_NUMBER: _ClassVar[int]
    projects: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, projects: _Optional[_Iterable[str]] = ...) -> None: ...

class SetChatProjectRequest(_message.Message):
    __slots__ = ("chat_id", "project", "related_projects")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    RELATED_PROJECTS_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    project: str
    related_projects: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, chat_id: _Optional[int] = ..., project: _Optional[str] = ..., related_projects: _Optional[_Iterable[str]] = ...) -> None: ...

class SetChatArchivedRequest(_message.Message):
    __slots__ = ("chat_id", "archived")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    archived: bool
    def __init__(self, chat_id: _Optional[int] = ..., archived: _Optional[bool] = ...) -> None: ...

class SearchChatsRequest(_message.Message):
    __slots__ = ("query", "pagination")
    QUERY_FIELD_NUMBER: _ClassVar[int]
    PAGINATION_FIELD_NUMBER: _ClassVar[int]
    query: str
    pagination: _common_pb2.Pagination
    def __init__(self, query: _Optional[str] = ..., pagination: _Optional[_Union[_common_pb2.Pagination, _Mapping]] = ...) -> None: ...

class ChatSearchHit(_message.Message):
    __slots__ = ("chat", "message_id", "snippet")
    CHAT_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_ID_FIELD_NUMBER: _ClassVar[int]
    SNIPPET_FIELD_NUMBER: _ClassVar[int]
    chat: Chat
    message_id: int
    snippet: str
    def __init__(self, chat: _Optional[_Union[Chat, _Mapping]] = ..., message_id: _Optional[int] = ..., snippet: _Optional[str] = ...) -> None: ...

class SearchChatsResponse(_message.Message):
    __slots__ = ("hits",)
    HITS_FIELD_NUMBER: _ClassVar[int]
    hits: _containers.RepeatedCompositeFieldContainer[ChatSearchHit]
    def __init__(self, hits: _Optional[_Iterable[_Union[ChatSearchHit, _Mapping]]] = ...) -> None: ...

class ForkChatRequest(_message.Message):
    __slots__ = ("chat_id", "message_id")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    message_id: int
    def __init__(self, chat_id: _Optional[int] = ..., message_id: _Optional[int] = ...) -> None: ...

class RevertChatRequest(_message.Message):
    __slots__ = ("chat_id", "message_id")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    message_id: int
    def __init__(self, chat_id: _Optional[int] = ..., message_id: _Optional[int] = ...) -> None: ...

class RevertChatResponse(_message.Message):
    __slots__ = ("text", "upload_ids", "audio_upload_ids")
    TEXT_FIELD_NUMBER: _ClassVar[int]
    UPLOAD_IDS_FIELD_NUMBER: _ClassVar[int]
    AUDIO_UPLOAD_IDS_FIELD_NUMBER: _ClassVar[int]
    text: str
    upload_ids: _containers.RepeatedScalarFieldContainer[int]
    audio_upload_ids: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, text: _Optional[str] = ..., upload_ids: _Optional[_Iterable[int]] = ..., audio_upload_ids: _Optional[_Iterable[int]] = ...) -> None: ...

class ListChatsResponse(_message.Message):
    __slots__ = ("chats",)
    CHATS_FIELD_NUMBER: _ClassVar[int]
    chats: _containers.RepeatedCompositeFieldContainer[Chat]
    def __init__(self, chats: _Optional[_Iterable[_Union[Chat, _Mapping]]] = ...) -> None: ...

class CreateChatRequest(_message.Message):
    __slots__ = ("title",)
    TITLE_FIELD_NUMBER: _ClassVar[int]
    title: str
    def __init__(self, title: _Optional[str] = ...) -> None: ...

class GetChatRequest(_message.Message):
    __slots__ = ("chat_id",)
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    def __init__(self, chat_id: _Optional[int] = ...) -> None: ...

class RenameChatRequest(_message.Message):
    __slots__ = ("chat_id", "title")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    title: str
    def __init__(self, chat_id: _Optional[int] = ..., title: _Optional[str] = ...) -> None: ...

class DeleteChatRequest(_message.Message):
    __slots__ = ("chat_id",)
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    def __init__(self, chat_id: _Optional[int] = ...) -> None: ...

class RunTurnRequest(_message.Message):
    __slots__ = ("chat_id", "text", "upload_ids", "client_id", "review")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    UPLOAD_IDS_FIELD_NUMBER: _ClassVar[int]
    CLIENT_ID_FIELD_NUMBER: _ClassVar[int]
    REVIEW_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    text: str
    upload_ids: _containers.RepeatedScalarFieldContainer[int]
    client_id: str
    review: ReviewTarget
    def __init__(self, chat_id: _Optional[int] = ..., text: _Optional[str] = ..., upload_ids: _Optional[_Iterable[int]] = ..., client_id: _Optional[str] = ..., review: _Optional[_Union[ReviewTarget, _Mapping]] = ...) -> None: ...

class ReviewTarget(_message.Message):
    __slots__ = ("kind", "branch", "sha", "instructions")
    KIND_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    SHA_FIELD_NUMBER: _ClassVar[int]
    INSTRUCTIONS_FIELD_NUMBER: _ClassVar[int]
    kind: ReviewKind
    branch: str
    sha: str
    instructions: str
    def __init__(self, kind: _Optional[_Union[ReviewKind, str]] = ..., branch: _Optional[str] = ..., sha: _Optional[str] = ..., instructions: _Optional[str] = ...) -> None: ...

class ChatEvent(_message.Message):
    __slots__ = ("token", "tool_call", "tool_result", "done", "error", "turn_started", "reasoning", "plan", "output", "diff", "question", "notice", "event_id")
    TOKEN_FIELD_NUMBER: _ClassVar[int]
    TOOL_CALL_FIELD_NUMBER: _ClassVar[int]
    TOOL_RESULT_FIELD_NUMBER: _ClassVar[int]
    DONE_FIELD_NUMBER: _ClassVar[int]
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TURN_STARTED_FIELD_NUMBER: _ClassVar[int]
    REASONING_FIELD_NUMBER: _ClassVar[int]
    PLAN_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_FIELD_NUMBER: _ClassVar[int]
    DIFF_FIELD_NUMBER: _ClassVar[int]
    QUESTION_FIELD_NUMBER: _ClassVar[int]
    NOTICE_FIELD_NUMBER: _ClassVar[int]
    EVENT_ID_FIELD_NUMBER: _ClassVar[int]
    token: TokenEvent
    tool_call: ToolCallEvent
    tool_result: ToolResultEvent
    done: DoneEvent
    error: ErrorEvent
    turn_started: TurnStartedEvent
    reasoning: ReasoningEvent
    plan: PlanEvent
    output: OutputEvent
    diff: DiffEvent
    question: QuestionEvent
    notice: NoticeEvent
    event_id: str
    def __init__(self, token: _Optional[_Union[TokenEvent, _Mapping]] = ..., tool_call: _Optional[_Union[ToolCallEvent, _Mapping]] = ..., tool_result: _Optional[_Union[ToolResultEvent, _Mapping]] = ..., done: _Optional[_Union[DoneEvent, _Mapping]] = ..., error: _Optional[_Union[ErrorEvent, _Mapping]] = ..., turn_started: _Optional[_Union[TurnStartedEvent, _Mapping]] = ..., reasoning: _Optional[_Union[ReasoningEvent, _Mapping]] = ..., plan: _Optional[_Union[PlanEvent, _Mapping]] = ..., output: _Optional[_Union[OutputEvent, _Mapping]] = ..., diff: _Optional[_Union[DiffEvent, _Mapping]] = ..., question: _Optional[_Union[QuestionEvent, _Mapping]] = ..., notice: _Optional[_Union[NoticeEvent, _Mapping]] = ..., event_id: _Optional[str] = ...) -> None: ...

class TurnStartedEvent(_message.Message):
    __slots__ = ("turn_id", "user_message_id")
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    USER_MESSAGE_ID_FIELD_NUMBER: _ClassVar[int]
    turn_id: int
    user_message_id: int
    def __init__(self, turn_id: _Optional[int] = ..., user_message_id: _Optional[int] = ...) -> None: ...

class TokenEvent(_message.Message):
    __slots__ = ("delta",)
    DELTA_FIELD_NUMBER: _ClassVar[int]
    delta: str
    def __init__(self, delta: _Optional[str] = ...) -> None: ...

class ToolCallEvent(_message.Message):
    __slots__ = ("name", "args")
    NAME_FIELD_NUMBER: _ClassVar[int]
    ARGS_FIELD_NUMBER: _ClassVar[int]
    name: str
    args: _struct_pb2.Struct
    def __init__(self, name: _Optional[str] = ..., args: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ...) -> None: ...

class Attachment(_message.Message):
    __slots__ = ("kind", "source", "caption")
    KIND_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    CAPTION_FIELD_NUMBER: _ClassVar[int]
    kind: str
    source: str
    caption: str
    def __init__(self, kind: _Optional[str] = ..., source: _Optional[str] = ..., caption: _Optional[str] = ...) -> None: ...

class ToolError(_message.Message):
    __slots__ = ("message", "code")
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    CODE_FIELD_NUMBER: _ClassVar[int]
    message: str
    code: str
    def __init__(self, message: _Optional[str] = ..., code: _Optional[str] = ...) -> None: ...

class ReasoningEvent(_message.Message):
    __slots__ = ("delta",)
    DELTA_FIELD_NUMBER: _ClassVar[int]
    delta: str
    def __init__(self, delta: _Optional[str] = ...) -> None: ...

class PlanStep(_message.Message):
    __slots__ = ("step", "status")
    STEP_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    step: str
    status: PlanStepStatus
    def __init__(self, step: _Optional[str] = ..., status: _Optional[_Union[PlanStepStatus, str]] = ...) -> None: ...

class PlanEvent(_message.Message):
    __slots__ = ("steps", "explanation")
    STEPS_FIELD_NUMBER: _ClassVar[int]
    EXPLANATION_FIELD_NUMBER: _ClassVar[int]
    steps: _containers.RepeatedCompositeFieldContainer[PlanStep]
    explanation: str
    def __init__(self, steps: _Optional[_Iterable[_Union[PlanStep, _Mapping]]] = ..., explanation: _Optional[str] = ...) -> None: ...

class OutputEvent(_message.Message):
    __slots__ = ("delta", "command_id")
    DELTA_FIELD_NUMBER: _ClassVar[int]
    COMMAND_ID_FIELD_NUMBER: _ClassVar[int]
    delta: str
    command_id: str
    def __init__(self, delta: _Optional[str] = ..., command_id: _Optional[str] = ...) -> None: ...

class DiffEvent(_message.Message):
    __slots__ = ("diff", "truncated")
    DIFF_FIELD_NUMBER: _ClassVar[int]
    TRUNCATED_FIELD_NUMBER: _ClassVar[int]
    diff: str
    truncated: bool
    def __init__(self, diff: _Optional[str] = ..., truncated: _Optional[bool] = ...) -> None: ...

class AgentQuestion(_message.Message):
    __slots__ = ("title", "options")
    TITLE_FIELD_NUMBER: _ClassVar[int]
    OPTIONS_FIELD_NUMBER: _ClassVar[int]
    title: str
    options: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, title: _Optional[str] = ..., options: _Optional[_Iterable[str]] = ...) -> None: ...

class QuestionEvent(_message.Message):
    __slots__ = ("questions",)
    QUESTIONS_FIELD_NUMBER: _ClassVar[int]
    questions: _containers.RepeatedCompositeFieldContainer[AgentQuestion]
    def __init__(self, questions: _Optional[_Iterable[_Union[AgentQuestion, _Mapping]]] = ...) -> None: ...

class NoticeEvent(_message.Message):
    __slots__ = ("kind", "text")
    KIND_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    kind: str
    text: str
    def __init__(self, kind: _Optional[str] = ..., text: _Optional[str] = ...) -> None: ...

class ToolResultEvent(_message.Message):
    __slots__ = ("name", "text", "attachments", "error")
    NAME_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    ATTACHMENTS_FIELD_NUMBER: _ClassVar[int]
    ERROR_FIELD_NUMBER: _ClassVar[int]
    name: str
    text: str
    attachments: _containers.RepeatedCompositeFieldContainer[Attachment]
    error: ToolError
    def __init__(self, name: _Optional[str] = ..., text: _Optional[str] = ..., attachments: _Optional[_Iterable[_Union[Attachment, _Mapping]]] = ..., error: _Optional[_Union[ToolError, _Mapping]] = ...) -> None: ...

class DoneEvent(_message.Message):
    __slots__ = ("chat_id", "final_text", "message", "steered_fallback", "queued")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    FINAL_TEXT_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_FIELD_NUMBER: _ClassVar[int]
    STEERED_FALLBACK_FIELD_NUMBER: _ClassVar[int]
    QUEUED_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    final_text: str
    message: _message_pb2.Message
    steered_fallback: bool
    queued: bool
    def __init__(self, chat_id: _Optional[int] = ..., final_text: _Optional[str] = ..., message: _Optional[_Union[_message_pb2.Message, _Mapping]] = ..., steered_fallback: _Optional[bool] = ..., queued: _Optional[bool] = ...) -> None: ...

class ErrorEvent(_message.Message):
    __slots__ = ("code", "detail")
    CODE_FIELD_NUMBER: _ClassVar[int]
    DETAIL_FIELD_NUMBER: _ClassVar[int]
    code: str
    detail: str
    def __init__(self, code: _Optional[str] = ..., detail: _Optional[str] = ...) -> None: ...

class InterruptTurnRequest(_message.Message):
    __slots__ = ("chat_id",)
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    def __init__(self, chat_id: _Optional[int] = ...) -> None: ...

class InterruptTurnResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class TailTurnRequest(_message.Message):
    __slots__ = ("chat_id", "after_id", "turn_id")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    AFTER_ID_FIELD_NUMBER: _ClassVar[int]
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    after_id: str
    turn_id: int
    def __init__(self, chat_id: _Optional[int] = ..., after_id: _Optional[str] = ..., turn_id: _Optional[int] = ...) -> None: ...

class SteerTurnRequest(_message.Message):
    __slots__ = ("chat_id", "text")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    text: str
    def __init__(self, chat_id: _Optional[int] = ..., text: _Optional[str] = ...) -> None: ...

class SteerTurnResponse(_message.Message):
    __slots__ = ("accepted", "queued")
    ACCEPTED_FIELD_NUMBER: _ClassVar[int]
    QUEUED_FIELD_NUMBER: _ClassVar[int]
    accepted: bool
    queued: bool
    def __init__(self, accepted: _Optional[bool] = ..., queued: _Optional[bool] = ...) -> None: ...

class ListenSpeechRequest(_message.Message):
    __slots__ = ("turn_id",)
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    turn_id: int
    def __init__(self, turn_id: _Optional[int] = ...) -> None: ...

class SpeechChunk(_message.Message):
    __slots__ = ("audio",)
    AUDIO_FIELD_NUMBER: _ClassVar[int]
    audio: bytes
    def __init__(self, audio: _Optional[bytes] = ...) -> None: ...

class StreamChatActivityRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ChatTurnStarted(_message.Message):
    __slots__ = ("turn_id",)
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    turn_id: int
    def __init__(self, turn_id: _Optional[int] = ...) -> None: ...

class ChatTurnEnded(_message.Message):
    __slots__ = ("turn_id",)
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    turn_id: int
    def __init__(self, turn_id: _Optional[int] = ...) -> None: ...

class ChatMessageChanged(_message.Message):
    __slots__ = ("message_id",)
    MESSAGE_ID_FIELD_NUMBER: _ClassVar[int]
    message_id: int
    def __init__(self, message_id: _Optional[int] = ...) -> None: ...

class ChatActivityReady(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ChatActivityEvent(_message.Message):
    __slots__ = ("chat_id", "turn_started", "turn_ended", "message_changed", "ready")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    TURN_STARTED_FIELD_NUMBER: _ClassVar[int]
    TURN_ENDED_FIELD_NUMBER: _ClassVar[int]
    MESSAGE_CHANGED_FIELD_NUMBER: _ClassVar[int]
    READY_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    turn_started: ChatTurnStarted
    turn_ended: ChatTurnEnded
    message_changed: ChatMessageChanged
    ready: ChatActivityReady
    def __init__(self, chat_id: _Optional[int] = ..., turn_started: _Optional[_Union[ChatTurnStarted, _Mapping]] = ..., turn_ended: _Optional[_Union[ChatTurnEnded, _Mapping]] = ..., message_changed: _Optional[_Union[ChatMessageChanged, _Mapping]] = ..., ready: _Optional[_Union[ChatActivityReady, _Mapping]] = ...) -> None: ...

class StreamCodexUsageRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class RefreshCodexUsageRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class UseLimitResetCreditRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class UseLimitResetCreditResponse(_message.Message):
    __slots__ = ("outcome", "usage")
    OUTCOME_FIELD_NUMBER: _ClassVar[int]
    USAGE_FIELD_NUMBER: _ClassVar[int]
    outcome: str
    usage: CodexUsage
    def __init__(self, outcome: _Optional[str] = ..., usage: _Optional[_Union[CodexUsage, _Mapping]] = ...) -> None: ...

class UsageWindow(_message.Message):
    __slots__ = ("used_percent", "window_minutes", "resets_at")
    USED_PERCENT_FIELD_NUMBER: _ClassVar[int]
    WINDOW_MINUTES_FIELD_NUMBER: _ClassVar[int]
    RESETS_AT_FIELD_NUMBER: _ClassVar[int]
    used_percent: float
    window_minutes: int
    resets_at: _timestamp_pb2.Timestamp
    def __init__(self, used_percent: _Optional[float] = ..., window_minutes: _Optional[int] = ..., resets_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class CodexUsage(_message.Message):
    __slots__ = ("plan_type", "primary", "secondary", "limited_until", "reset_credits")
    PLAN_TYPE_FIELD_NUMBER: _ClassVar[int]
    PRIMARY_FIELD_NUMBER: _ClassVar[int]
    SECONDARY_FIELD_NUMBER: _ClassVar[int]
    LIMITED_UNTIL_FIELD_NUMBER: _ClassVar[int]
    RESET_CREDITS_FIELD_NUMBER: _ClassVar[int]
    plan_type: str
    primary: UsageWindow
    secondary: UsageWindow
    limited_until: _timestamp_pb2.Timestamp
    reset_credits: int
    def __init__(self, plan_type: _Optional[str] = ..., primary: _Optional[_Union[UsageWindow, _Mapping]] = ..., secondary: _Optional[_Union[UsageWindow, _Mapping]] = ..., limited_until: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., reset_credits: _Optional[int] = ...) -> None: ...
