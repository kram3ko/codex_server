"""What a voice call reports to the caller's browser while it runs."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class CallRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class _CallEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CallAnswer(_CallEvent):
    """Codex's SDP answer; the browser connects to the voice service with it."""

    sdp: str


class CallTranscript(_CallEvent):
    """A piece of what was said; `done` closes the utterance with its whole text."""

    role: CallRole
    text: str
    done: bool


class CallAgent(_CallEvent):
    """Whether the coding agent is working on something the voice handed it."""

    working: bool


class CallEnded(_CallEvent):
    reason: str


class CallVoice(BaseModel):
    model_config = ConfigDict(frozen=True)

    voice: str
    name: str
    description: str | None = None
    accent: str | None = None
    preview_url: str | None = None


class VoiceChoice(BaseModel):
    model_config = ConfigDict(frozen=True)

    selected: str
    voices: list[CallVoice]


type CallEvent = CallAnswer | CallTranscript | CallAgent | CallEnded
