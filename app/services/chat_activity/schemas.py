"""DTOs / enums for chat-activity pub/sub."""

from enum import StrEnum


class ChatActivityKind(StrEnum):
    STARTED = "started"
    ENDED = "ended"
    # A saved message got something added later, such as its spoken reply.
    MESSAGE_CHANGED = "message_changed"
