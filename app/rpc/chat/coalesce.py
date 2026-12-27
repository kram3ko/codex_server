"""Glues streamed deltas of one kind into fewer events for the client.

Reply text and reasoning arrive token by token; each event sent on is a
stream write, a database update and a frame to the browser, so pieces of
the same kind travel together. Command output is not glued: it comes in
chunks already and often slowly, so holding it would freeze the screen
until the command printed enough.
"""

from collections.abc import Callable
from enum import StrEnum

from app.grpc_generated.codex.v1 import chat_pb2


class DeltaKind(StrEnum):
    TOKEN = "token"
    REASONING = "reasoning"


_WRAP: dict[DeltaKind, Callable[[str], chat_pb2.ChatEvent]] = {
    DeltaKind.TOKEN: lambda text: chat_pb2.ChatEvent(token=chat_pb2.TokenEvent(delta=text)),
    DeltaKind.REASONING: lambda text: chat_pb2.ChatEvent(
        reasoning=chat_pb2.ReasoningEvent(delta=text)
    ),
}


class DeltaCoalescer:
    def __init__(self, limit_bytes: int) -> None:
        self._limit_bytes = limit_bytes
        self._kind: DeltaKind | None = None
        self._parts: list[str] = []
        self._size = 0

    def add(self, kind: DeltaKind, delta: str) -> list[chat_pb2.ChatEvent]:
        """Events ready to send: what was held of another kind, and this kind once full."""
        ready: list[chat_pb2.ChatEvent] = []
        if self._kind is not kind:
            held = self.flush()
            if held is not None:
                ready.append(held)
            self._kind = kind
        self._parts.append(delta)
        self._size += len(delta.encode())
        if self._size >= self._limit_bytes:
            full = self.flush()
            if full is not None:
                ready.append(full)
        return ready

    def flush(self) -> chat_pb2.ChatEvent | None:
        if self._kind is None or not self._parts:
            return None
        event = _WRAP[self._kind]("".join(self._parts))
        self._parts = []
        self._size = 0
        return event
