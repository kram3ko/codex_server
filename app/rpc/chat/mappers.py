"""Codex usage as protobuf for the chat RPC."""

from app.grpc_generated.codex.v1 import chat_pb2
from app.services.codex_usage.service import CodexUsage, UsageWindow
from app.services.protobuf import to_ts


def codex_usage_to_pb(u: CodexUsage) -> chat_pb2.CodexUsage:
    msg = chat_pb2.CodexUsage(reset_credits=u.reset_credits)
    if u.plan_type:
        msg.plan_type = u.plan_type
    if u.primary is not None:
        msg.primary.CopyFrom(_usage_window_to_pb(u.primary))
    if u.secondary is not None:
        msg.secondary.CopyFrom(_usage_window_to_pb(u.secondary))
    if u.limited_until is not None:
        msg.limited_until.CopyFrom(to_ts(u.limited_until))
    return msg


def _usage_window_to_pb(w: UsageWindow) -> chat_pb2.UsageWindow:
    msg = chat_pb2.UsageWindow(used_percent=w.used_percent, window_minutes=w.window_minutes)
    if w.resets_at is not None:
        msg.resets_at.CopyFrom(to_ts(w.resets_at))
    return msg
