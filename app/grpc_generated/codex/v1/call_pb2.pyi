from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class CallRole(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    CALL_ROLE_UNSPECIFIED: _ClassVar[CallRole]
    CALL_ROLE_USER: _ClassVar[CallRole]
    CALL_ROLE_ASSISTANT: _ClassVar[CallRole]
CALL_ROLE_UNSPECIFIED: CallRole
CALL_ROLE_USER: CallRole
CALL_ROLE_ASSISTANT: CallRole

class StartCallRequest(_message.Message):
    __slots__ = ("chat_id", "sdp")
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    SDP_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    sdp: str
    def __init__(self, chat_id: _Optional[int] = ..., sdp: _Optional[str] = ...) -> None: ...

class EndCallRequest(_message.Message):
    __slots__ = ("chat_id",)
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    chat_id: int
    def __init__(self, chat_id: _Optional[int] = ...) -> None: ...

class EndCallResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ListCallVoicesRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CallVoice(_message.Message):
    __slots__ = ("voice", "name", "description", "accent", "preview_url")
    VOICE_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    ACCENT_FIELD_NUMBER: _ClassVar[int]
    PREVIEW_URL_FIELD_NUMBER: _ClassVar[int]
    voice: str
    name: str
    description: str
    accent: str
    preview_url: str
    def __init__(self, voice: _Optional[str] = ..., name: _Optional[str] = ..., description: _Optional[str] = ..., accent: _Optional[str] = ..., preview_url: _Optional[str] = ...) -> None: ...

class CallVoices(_message.Message):
    __slots__ = ("selected", "voices")
    SELECTED_FIELD_NUMBER: _ClassVar[int]
    VOICES_FIELD_NUMBER: _ClassVar[int]
    selected: str
    voices: _containers.RepeatedCompositeFieldContainer[CallVoice]
    def __init__(self, selected: _Optional[str] = ..., voices: _Optional[_Iterable[_Union[CallVoice, _Mapping]]] = ...) -> None: ...

class SetCallVoiceRequest(_message.Message):
    __slots__ = ("voice",)
    VOICE_FIELD_NUMBER: _ClassVar[int]
    voice: str
    def __init__(self, voice: _Optional[str] = ...) -> None: ...

class SetCallVoiceResponse(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CallAnswer(_message.Message):
    __slots__ = ("sdp",)
    SDP_FIELD_NUMBER: _ClassVar[int]
    sdp: str
    def __init__(self, sdp: _Optional[str] = ...) -> None: ...

class CallTranscript(_message.Message):
    __slots__ = ("role", "text", "done")
    ROLE_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    DONE_FIELD_NUMBER: _ClassVar[int]
    role: CallRole
    text: str
    done: bool
    def __init__(self, role: _Optional[_Union[CallRole, str]] = ..., text: _Optional[str] = ..., done: _Optional[bool] = ...) -> None: ...

class CallAgent(_message.Message):
    __slots__ = ("working",)
    WORKING_FIELD_NUMBER: _ClassVar[int]
    working: bool
    def __init__(self, working: _Optional[bool] = ...) -> None: ...

class CallEnded(_message.Message):
    __slots__ = ("reason",)
    REASON_FIELD_NUMBER: _ClassVar[int]
    reason: str
    def __init__(self, reason: _Optional[str] = ...) -> None: ...

class CallEvent(_message.Message):
    __slots__ = ("answer", "transcript", "agent", "ended")
    ANSWER_FIELD_NUMBER: _ClassVar[int]
    TRANSCRIPT_FIELD_NUMBER: _ClassVar[int]
    AGENT_FIELD_NUMBER: _ClassVar[int]
    ENDED_FIELD_NUMBER: _ClassVar[int]
    answer: CallAnswer
    transcript: CallTranscript
    agent: CallAgent
    ended: CallEnded
    def __init__(self, answer: _Optional[_Union[CallAnswer, _Mapping]] = ..., transcript: _Optional[_Union[CallTranscript, _Mapping]] = ..., agent: _Optional[_Union[CallAgent, _Mapping]] = ..., ended: _Optional[_Union[CallEnded, _Mapping]] = ...) -> None: ...
