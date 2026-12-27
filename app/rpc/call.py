"""CallService — a live voice conversation with Codex in a web chat."""

from collections.abc import AsyncIterator
from typing import override

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext

from app.grpc_generated.codex.v1 import call_pb2
from app.grpc_generated.codex.v1.call_connect import CallService as CallProtocol
from app.rpc._auth import require_user
from app.services.codex.transport import AppServerError
from app.services.turns.tasks import queue_drain
from app.services.voice_calls.default import call_voices, voice_calls
from app.services.voice_calls.schemas import (
    CallAgent,
    CallAnswer,
    CallEnded,
    CallEvent,
    CallRole,
    CallTranscript,
    VoiceChoice,
)
from app.services.voice_calls.service import (
    CallBusy,
    CallChatMissing,
    CallFailed,
    CallNotAllowed,
    CallRefused,
)
from app.services.voice_calls.voices import UnknownVoice

_REFUSAL_CODES: dict[type[CallRefused], Code] = {
    CallNotAllowed: Code.PERMISSION_DENIED,
    CallChatMissing: Code.NOT_FOUND,
    CallBusy: Code.FAILED_PRECONDITION,
}
_ROLE_TO_PB = {
    CallRole.USER: call_pb2.CALL_ROLE_USER,
    CallRole.ASSISTANT: call_pb2.CALL_ROLE_ASSISTANT,
}


class CallRPC(CallProtocol):
    @override
    async def start_call(
        self, request: call_pb2.StartCallRequest, ctx: RequestContext
    ) -> AsyncIterator[call_pb2.CallEvent]:
        user = await require_user(ctx)
        if not request.sdp.strip():
            raise ConnectError(Code.INVALID_ARGUMENT, "an SDP offer is required")
        try:
            async for event in voice_calls.run(user, request.chat_id, request.sdp):
                yield _to_pb(event)
        except CallRefused as exc:
            raise ConnectError(_REFUSAL_CODES[type(exc)], str(exc)) from exc
        except (CallFailed, AppServerError) as exc:
            raise ConnectError(Code.UNAVAILABLE, f"the call dropped: {exc}") from exc
        finally:
            # Messages queued while the call was on can go now.
            await queue_drain.send_next(request.chat_id)

    @override
    async def end_call(
        self, request: call_pb2.EndCallRequest, ctx: RequestContext
    ) -> call_pb2.EndCallResponse:
        user = await require_user(ctx)
        try:
            await voice_calls.end(user, request.chat_id)
        except CallChatMissing as exc:
            raise ConnectError(Code.NOT_FOUND, str(exc)) from exc
        return call_pb2.EndCallResponse()

    @override
    async def list_call_voices(
        self, request: call_pb2.ListCallVoicesRequest, ctx: RequestContext
    ) -> call_pb2.CallVoices:
        del request
        user = await require_user(ctx)
        try:
            choice = await call_voices.list(user)
        except CallNotAllowed as exc:
            raise ConnectError(Code.PERMISSION_DENIED, str(exc)) from exc
        except AppServerError as exc:
            raise ConnectError(Code.UNAVAILABLE, str(exc)) from exc
        return _voices_to_pb(choice)

    @override
    async def set_call_voice(
        self, request: call_pb2.SetCallVoiceRequest, ctx: RequestContext
    ) -> call_pb2.SetCallVoiceResponse:
        user = await require_user(ctx)
        try:
            await call_voices.choose(user, request.voice)
        except CallNotAllowed as exc:
            raise ConnectError(Code.PERMISSION_DENIED, str(exc)) from exc
        except UnknownVoice as exc:
            raise ConnectError(Code.INVALID_ARGUMENT, str(exc)) from exc
        except AppServerError as exc:
            raise ConnectError(Code.UNAVAILABLE, str(exc)) from exc
        return call_pb2.SetCallVoiceResponse()


def _voices_to_pb(choice: VoiceChoice) -> call_pb2.CallVoices:
    return call_pb2.CallVoices(
        selected=choice.selected,
        voices=[
            call_pb2.CallVoice(
                voice=voice.voice,
                name=voice.name,
                description=voice.description,
                accent=voice.accent,
                preview_url=voice.preview_url,
            )
            for voice in choice.voices
        ],
    )


def _to_pb(event: CallEvent) -> call_pb2.CallEvent:
    match event:
        case CallAnswer(sdp=sdp):
            return call_pb2.CallEvent(answer=call_pb2.CallAnswer(sdp=sdp))
        case CallTranscript(role=role, text=text, done=done):
            return call_pb2.CallEvent(
                transcript=call_pb2.CallTranscript(role=_ROLE_TO_PB[role], text=text, done=done)
            )
        case CallAgent(working=working):
            return call_pb2.CallEvent(agent=call_pb2.CallAgent(working=working))
        case CallEnded(reason=reason):
            return call_pb2.CallEvent(ended=call_pb2.CallEnded(reason=reason))
