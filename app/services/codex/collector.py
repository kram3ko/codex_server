"""What one Codex turn has produced so far: streamed text, tool calls,
attachments, notices and the final text, gathered by `absorb(ev)`."""

from dataclasses import dataclass, field

from app.services.codex.events import (
    Attachment,
    ChatEvent,
    DoneEvent,
    NoticeEvent,
    NoticeRecord,
    TokenEvent,
    ToolCallEvent,
    ToolCallRecord,
    ToolResultEvent,
)


@dataclass(slots=True)
class StreamCollector:
    buffer: str = ""
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)
    notices: list[NoticeRecord] = field(default_factory=list)
    final_text: str = ""
    done_seen: bool = False

    def absorb(self, ev: ChatEvent) -> None:
        """Apply ev до акумулятора. Error-event'и caller обробляє сам — тут
        ми лише накопичуємо стан до моменту Done/Drop."""
        match ev:
            case TokenEvent(delta=delta):
                self.buffer += delta
            case ToolCallEvent(name=name, args=args):
                self.tool_calls.append({"name": name, "args": args})
            case ToolResultEvent(attachments=tool_files):
                self.attachments.extend(tool_files)
            case NoticeEvent(kind=kind, text=text):
                self.notices.append({"kind": kind, "text": text})
            case DoneEvent(final_text=ft):
                self.final_text = ft
                self.done_seen = True
