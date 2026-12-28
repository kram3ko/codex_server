from codex.v1 import common_pb2 as _common_pb2
from google.protobuf import struct_pb2 as _struct_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class ReasoningEffortOption(_message.Message):
    __slots__ = ("value", "description")
    VALUE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    value: str
    description: str
    def __init__(self, value: _Optional[str] = ..., description: _Optional[str] = ...) -> None: ...

class CodexModel(_message.Message):
    __slots__ = ("id", "display_name", "description", "is_default", "default_reasoning_effort", "supported_reasoning_efforts")
    ID_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    IS_DEFAULT_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_REASONING_EFFORT_FIELD_NUMBER: _ClassVar[int]
    SUPPORTED_REASONING_EFFORTS_FIELD_NUMBER: _ClassVar[int]
    id: str
    display_name: str
    description: str
    is_default: bool
    default_reasoning_effort: str
    supported_reasoning_efforts: _containers.RepeatedCompositeFieldContainer[ReasoningEffortOption]
    def __init__(self, id: _Optional[str] = ..., display_name: _Optional[str] = ..., description: _Optional[str] = ..., is_default: _Optional[bool] = ..., default_reasoning_effort: _Optional[str] = ..., supported_reasoning_efforts: _Optional[_Iterable[_Union[ReasoningEffortOption, _Mapping]]] = ...) -> None: ...

class ListModelsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ListModelsResponse(_message.Message):
    __slots__ = ("models", "fallback_reasoning_effort")
    MODELS_FIELD_NUMBER: _ClassVar[int]
    FALLBACK_REASONING_EFFORT_FIELD_NUMBER: _ClassVar[int]
    models: _containers.RepeatedCompositeFieldContainer[CodexModel]
    fallback_reasoning_effort: str
    def __init__(self, models: _Optional[_Iterable[_Union[CodexModel, _Mapping]]] = ..., fallback_reasoning_effort: _Optional[str] = ...) -> None: ...

class CodexPreferences(_message.Message):
    __slots__ = ("model", "reasoning_effort")
    MODEL_FIELD_NUMBER: _ClassVar[int]
    REASONING_EFFORT_FIELD_NUMBER: _ClassVar[int]
    model: str
    reasoning_effort: str
    def __init__(self, model: _Optional[str] = ..., reasoning_effort: _Optional[str] = ...) -> None: ...

class GetPreferencesRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class UpdatePreferencesRequest(_message.Message):
    __slots__ = ("model", "reasoning_effort")
    MODEL_FIELD_NUMBER: _ClassVar[int]
    REASONING_EFFORT_FIELD_NUMBER: _ClassVar[int]
    model: str
    reasoning_effort: str
    def __init__(self, model: _Optional[str] = ..., reasoning_effort: _Optional[str] = ...) -> None: ...

class CallRequest(_message.Message):
    __slots__ = ("method", "params", "chat_id")
    METHOD_FIELD_NUMBER: _ClassVar[int]
    PARAMS_FIELD_NUMBER: _ClassVar[int]
    CHAT_ID_FIELD_NUMBER: _ClassVar[int]
    method: str
    params: _struct_pb2.Struct
    chat_id: int
    def __init__(self, method: _Optional[str] = ..., params: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., chat_id: _Optional[int] = ...) -> None: ...

class CallResponse(_message.Message):
    __slots__ = ("result",)
    RESULT_FIELD_NUMBER: _ClassVar[int]
    result: _struct_pb2.Value
    def __init__(self, result: _Optional[_Union[_struct_pb2.Value, _Mapping]] = ...) -> None: ...

class CodexAccount(_message.Message):
    __slots__ = ("sidecar", "signed_in", "kind", "email", "plan", "reachable")
    SIDECAR_FIELD_NUMBER: _ClassVar[int]
    SIGNED_IN_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    EMAIL_FIELD_NUMBER: _ClassVar[int]
    PLAN_FIELD_NUMBER: _ClassVar[int]
    REACHABLE_FIELD_NUMBER: _ClassVar[int]
    sidecar: str
    signed_in: bool
    kind: str
    email: str
    plan: str
    reachable: bool
    def __init__(self, sidecar: _Optional[str] = ..., signed_in: _Optional[bool] = ..., kind: _Optional[str] = ..., email: _Optional[str] = ..., plan: _Optional[str] = ..., reachable: _Optional[bool] = ...) -> None: ...

class ListAccountsRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ListAccountsResponse(_message.Message):
    __slots__ = ("accounts",)
    ACCOUNTS_FIELD_NUMBER: _ClassVar[int]
    accounts: _containers.RepeatedCompositeFieldContainer[CodexAccount]
    def __init__(self, accounts: _Optional[_Iterable[_Union[CodexAccount, _Mapping]]] = ...) -> None: ...

class StartSignInRequest(_message.Message):
    __slots__ = ("sidecar",)
    SIDECAR_FIELD_NUMBER: _ClassVar[int]
    sidecar: str
    def __init__(self, sidecar: _Optional[str] = ...) -> None: ...

class StartSignInResponse(_message.Message):
    __slots__ = ("login_id", "verification_url", "user_code")
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    VERIFICATION_URL_FIELD_NUMBER: _ClassVar[int]
    USER_CODE_FIELD_NUMBER: _ClassVar[int]
    login_id: str
    verification_url: str
    user_code: str
    def __init__(self, login_id: _Optional[str] = ..., verification_url: _Optional[str] = ..., user_code: _Optional[str] = ...) -> None: ...

class GetSignInRequest(_message.Message):
    __slots__ = ("login_id",)
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    login_id: str
    def __init__(self, login_id: _Optional[str] = ...) -> None: ...

class GetSignInResponse(_message.Message):
    __slots__ = ("status",)
    STATUS_FIELD_NUMBER: _ClassVar[int]
    status: str
    def __init__(self, status: _Optional[str] = ...) -> None: ...

class CancelSignInRequest(_message.Message):
    __slots__ = ("sidecar", "login_id")
    SIDECAR_FIELD_NUMBER: _ClassVar[int]
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    sidecar: str
    login_id: str
    def __init__(self, sidecar: _Optional[str] = ..., login_id: _Optional[str] = ...) -> None: ...

class SignOutRequest(_message.Message):
    __slots__ = ("sidecar",)
    SIDECAR_FIELD_NUMBER: _ClassVar[int]
    sidecar: str
    def __init__(self, sidecar: _Optional[str] = ...) -> None: ...
