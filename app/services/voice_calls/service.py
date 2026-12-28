"""A live voice conversation with Codex in one of the user's web chats.

The browser and OpenAI's voice service exchange audio directly over WebRTC;
this side only hands Codex the browser's SDP offer, passes the answer back,
and follows the call on the Codex connection. What is said lands in the
chat as messages, and so does what the coding agent answers when the voice
hands it work: Codex runs those turns itself, outside the turn pipeline,
which is why no other turn may start in the chat while a call lasts.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, aclosing
from dataclasses import dataclass, field
from enum import StrEnum

import structlog
import websockets
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ChatSource, MessageRole, User, UserRole
from app.services.chats.gate import hold_chat
from app.services.chats.service import ChatService
from app.services.codex.client import CodexClient
from app.services.codex.shared import Method
from app.services.codex.transport import AppServerError, Notification
from app.services.messages.service import MessageService
from app.services.turns.service import TurnService
from app.services.voice_calls.lock import CallLock
from app.services.voice_calls.schemas import (
    CallAgent,
    CallAnswer,
    CallEnded,
    CallEvent,
    CallRole,
    CallTranscript,
)

# Only protocol v3 (gpt-live-*-codex) answers on a ChatGPT sign-in; v1 and v2
# are refused by the voice service there.
REALTIME_VERSION = "v3"
OUTPUT_AUDIO = "audio"
CALL_META_KEY = "voice_call"
ENDED_BY_CODEX = "ended"
ENDED_BY_LIMIT = "time limit reached"

_HANDOFF = "turnInputAccepted"
_AGENT_MESSAGE = "agentMessage"
_MESSAGE_ROLE = {CallRole.USER: MessageRole.USER, CallRole.ASSISTANT: MessageRole.ASSISTANT}
_STOP_ERRORS = (AppServerError, OSError, RuntimeError, websockets.WebSocketException)


class _Notif(StrEnum):
    SDP = "thread/realtime/sdp"
    TRANSCRIPT_DELTA = "thread/realtime/transcript/delta"
    TRANSCRIPT_DONE = "thread/realtime/transcript/done"
    ITEM_COMPLETED = "thread/realtime/item/completed"
    ERROR = "thread/realtime/error"
    CLOSED = "thread/realtime/closed"
    AGENT_ITEM_COMPLETED = "item/completed"
    AGENT_TURN_COMPLETED = "turn/completed"


type ClientOpener = Callable[[int, int, bool], AbstractAsyncContextManager[CodexClient]]

log = structlog.get_logger(__name__)


@dataclass
class _Progress:
    # The agent's last message of each turn the voice handed it, by turn id.
    handed: dict[str, str] = field(default_factory=dict)
    # Speech heard so far of utterances not yet closed, by speaker.
    unfinished: dict[CallRole, str] = field(default_factory=dict)


class CallRefused(Exception):
    """The call did not start; nothing was changed."""


class CallNotAllowed(CallRefused):
    pass


class CallChatMissing(CallRefused):
    pass


class CallBusy(CallRefused):
    pass


class CallFailed(Exception):
    """The voice service or Codex dropped the call."""


class VoiceCalls:
    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        open_client: ClientOpener,
        lock: CallLock,
        chats: ChatService,
        turns: TurnService,
        messages: MessageService,
        max_seconds: int,
    ) -> None:
        self._sessions = sessions
        self._open_client = open_client
        self._lock = lock
        self._chats = chats
        self._turns = turns
        self._messages = messages
        self._max_seconds = max_seconds

    async def run(self, user: User, chat_id: int, offer_sdp: str) -> AsyncGenerator[CallEvent]:
        """Runs until the caller stops iterating (hangs up), Codex ends it or time runs out."""
        if not user.can_call:
            raise CallNotAllowed("voice calls are not enabled for this account")
        await self._check_chat_owner(user, chat_id)
        await self._admit(chat_id)
        try:
            async with self._open_client(chat_id, user.id, user.role is UserRole.ADMIN) as client:
                thread_id = await client.ensure_thread()
                if user.call_voice:
                    await _apply_voice(client, user.call_voice)
                await client.call(
                    Method.THREAD_REALTIME_START,
                    {
                        "threadId": thread_id,
                        "version": REALTIME_VERSION,
                        "outputModality": OUTPUT_AUDIO,
                        "transport": {"type": "webrtc", "sdp": offer_sdp},
                    },
                )
                hang_up = asyncio.create_task(self._stop_when_asked(client, thread_id, chat_id))
                hang_up.add_done_callback(_log_hang_up_failure)
                try:
                    async with aclosing(self._follow(client, chat_id)) as events:
                        async for event in events:
                            yield event
                finally:
                    hang_up.cancel()
                    await _stop(client, thread_id)
        finally:
            await self._lock.release(chat_id)

    async def end(self, user: User, chat_id: int) -> None:
        """Hangs up; Codex then closes the call, so what was said is saved before it ends."""
        await self._check_chat_owner(user, chat_id)
        await self._lock.hang_up(chat_id)

    async def _stop_when_asked(self, client: CodexClient, thread_id: str, chat_id: int) -> None:
        await self._lock.wait_hang_up(chat_id)
        log.info("voice_call_hang_up", chat_id=chat_id)
        await _stop(client, thread_id)

    async def _check_chat_owner(self, user: User, chat_id: int) -> None:
        async with self._sessions() as db:
            chat = await self._chats.get(db, chat_id)
            if chat is None or chat.user_id != user.id or chat.source is not ChatSource.WEB:
                raise CallChatMissing("chat not found")

    async def _admit(self, chat_id: int) -> None:
        async with self._sessions() as db:
            await hold_chat(db, chat_id)
            if await self._turns.get_active_for_chat(db, chat_id) is not None:
                raise CallBusy("wait for the reply to finish before calling")
            if not await self._lock.acquire(chat_id):
                raise CallBusy("a voice call is already on in this chat")

    async def _follow(self, client: CodexClient, chat_id: int) -> AsyncGenerator[CallEvent]:
        progress = _Progress()
        try:
            async with asyncio.timeout(self._max_seconds):
                async for note in client.notifications():
                    for event in await self._on(note, chat_id, progress):
                        yield event
                        if isinstance(event, CallEnded):
                            return
        except TimeoutError:
            yield CallEnded(reason=ENDED_BY_LIMIT)
        finally:
            # A hang-up can cut a sentence short; what was said of it still counts.
            for role, text in progress.unfinished.items():
                if text.strip():
                    await self._save(chat_id, _MESSAGE_ROLE[role], text.strip())

    async def _on(self, note: Notification, chat_id: int, progress: _Progress) -> list[CallEvent]:
        params = note.params
        handed = progress.handed
        match note.method:
            case _Notif.SDP:
                return [CallAnswer(sdp=params["sdp"])]
            case _Notif.TRANSCRIPT_DELTA:
                role = CallRole(params["role"])
                progress.unfinished[role] = progress.unfinished.get(role, "") + params["delta"]
                return [CallTranscript(role=role, text=params["delta"], done=False)]
            case _Notif.TRANSCRIPT_DONE:
                role = CallRole(params["role"])
                progress.unfinished.pop(role, None)
                text = params["text"].strip()
                if text:
                    await self._save(chat_id, _MESSAGE_ROLE[role], text)
                return [CallTranscript(role=role, text=text, done=True)]
            case _Notif.ITEM_COMPLETED if params["item"]["type"] == _HANDOFF:
                handed[params["item"]["turnId"]] = ""
                return [CallAgent(working=True)]
            case _Notif.AGENT_ITEM_COMPLETED if note.turn_id in handed:
                item = params["item"]
                if item["type"] == _AGENT_MESSAGE and item.get("text"):
                    handed[note.turn_id] = item["text"]
                return []
            case _Notif.AGENT_TURN_COMPLETED if params["turn"]["id"] in handed:
                answer = handed.pop(params["turn"]["id"])
                if answer:
                    await self._save(chat_id, MessageRole.ASSISTANT, answer)
                return [CallAgent(working=bool(handed))]
            case _Notif.ERROR:
                raise CallFailed(params["message"])
            case _Notif.CLOSED:
                log.info("voice_call_closed", chat_id=chat_id, reason=params.get("reason"))
                return [CallEnded(reason=params.get("reason") or ENDED_BY_CODEX)]
            case _:
                return []

    async def _save(self, chat_id: int, role: MessageRole, text: str) -> None:
        async with self._sessions() as db:
            await self._messages.append(db, chat_id, role, text, meta={CALL_META_KEY: True})
            await db.commit()


async def _apply_voice(client: CodexClient, voice: str) -> None:
    try:
        await client.call(Method.ACCOUNT_VOICE_SETTINGS_WRITE, {"voice": voice})
    except AppServerError as exc:
        log.warning("voice_call_voice_not_applied", voice=voice, error=str(exc))


def _log_hang_up_failure(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and (exc := task.exception()) is not None:
        log.warning("voice_call_hang_up_failed", error=repr(exc))


async def _stop(client: CodexClient, thread_id: str) -> None:
    try:
        await client.call(Method.THREAD_REALTIME_STOP, {"threadId": thread_id})
    except _STOP_ERRORS as exc:
        log.warning("voice_call_stop_failed", thread_id=thread_id, error=str(exc))
