"""Calls into the Codex app-server on behalf of a signed-in user."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import orjson

from app.config import settings
from app.db.base import SessionLocal
from app.models import User, UserRole
from app.services.chats.default import chat_service
from app.services.codex.client import CodexClient
from app.services.codex.codex_remote import one_shot_client
from app.services.codex_bridge.catalog import BridgeMethod, rule_for
from app.services.turns.default import turn_service

_THREAD_PARAM = "threadId"

type ClientOpener = Callable[[bool], AbstractAsyncContextManager[CodexClient]]


class BridgeError(Exception):
    """The call was not made."""


class BridgeDenied(BridgeError):
    pass


class BridgeChatMissing(BridgeError):
    pass


class BridgeBusy(BridgeError):
    pass


class BridgeAnswerTooLarge(BridgeError):
    pass


class CodexBridge:
    def __init__(self, open_client: ClientOpener = one_shot_client) -> None:
        self._open_client = open_client

    async def call(
        self,
        user: User,
        method: BridgeMethod,
        params: dict[str, Any],
        chat_id: int | None = None,
    ) -> Any:
        is_admin = user.role == UserRole.ADMIN
        rule = rule_for(method)
        if rule.access.needs_admin and not is_admin:
            raise BridgeDenied("administrator access required")
        thread_id: str | None = None
        if rule.access.needs_thread:
            thread_id = await self._own_thread(user, chat_id, idle_only=rule.idle_only)
            params = {**params, _THREAD_PARAM: thread_id}

        async with self._open_client(is_admin) as client:
            if thread_id is not None:
                await client.load_thread(thread_id)
            answer = await client.call(method, params)
        if len(orjson.dumps(answer)) > settings.CODEX_BRIDGE_MAX_ANSWER_BYTES:
            raise BridgeAnswerTooLarge(f"the answer to {method} is too large to pass on")
        return answer

    async def _own_thread(self, user: User, chat_id: int | None, *, idle_only: bool) -> str:
        if chat_id is None:
            raise BridgeChatMissing("this call needs a chat")
        async with SessionLocal() as db:
            chat = await chat_service.get(db, chat_id)
            if chat is None or chat.user_id != user.id:
                raise BridgeChatMissing("chat not found")
            if chat.codex_thread_id is None:
                raise BridgeChatMissing("the chat has no Codex thread yet")
            if idle_only and await turn_service.get_active_for_chat(db, chat_id) is not None:
                raise BridgeBusy("a turn is running in this chat")
            return chat.codex_thread_id
