"""Protobuf shapes shared by the RPC layer and the turn stream."""

from datetime import datetime
from typing import Any

from google.protobuf.struct_pb2 import Struct
from google.protobuf.timestamp_pb2 import Timestamp

from app.grpc_generated.codex.v1 import message_pb2
from app.models import Message, MessageRole

_MESSAGE_ROLE_PB = {r: getattr(message_pb2, f"MESSAGE_ROLE_{r.value}") for r in MessageRole}


def to_ts(dt: datetime) -> Timestamp:
    ts = Timestamp()
    ts.FromDatetime(dt)
    return ts


def to_struct(payload: dict[str, Any] | None) -> Struct | None:
    if payload is None:
        return None
    s = Struct()
    s.update(payload)
    return s


def message_to_pb(m: Message) -> message_pb2.Message:
    msg = message_pb2.Message(
        id=m.id,
        chat_id=m.chat_id,
        role=_MESSAGE_ROLE_PB[m.role],
        text=m.text,
        created_at=to_ts(m.created_at),
    )
    meta = to_struct(m.meta)
    if meta is not None:
        msg.meta.CopyFrom(meta)
    return msg
