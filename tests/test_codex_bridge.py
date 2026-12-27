from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.config import settings
from app.models import Chat, User, UserRole
from app.services.codex.client import CodexClient
from app.services.codex_bridge import service as bridge_module
from app.services.codex_bridge.catalog import BridgeMethod
from app.services.codex_bridge.service import (
    BridgeAnswerTooLarge,
    BridgeBusy,
    BridgeChatMissing,
    BridgeDenied,
    CodexBridge,
)

THREAD = "thread-1"
OWNER = 7


class _Sidecar:
    """Stands in for the app-server: records what it was asked and by whom."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.loaded: list[str] = []
        self.opened_as_admin: list[bool] = []
        self._answers = answers

    @asynccontextmanager
    async def open(self, is_admin: bool) -> AsyncIterator[CodexClient]:
        self.opened_as_admin.append(is_admin)
        client = create_autospec(CodexClient, instance=True)

        async def call(method: str, params: dict[str, Any]) -> Any:
            self.calls.append((str(method), params))
            return self._answers.get(str(method), {})

        async def load_thread(thread_id: str) -> None:
            self.loaded.append(thread_id)

        client.call.side_effect = call
        client.load_thread.side_effect = load_thread
        yield client


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch) -> Chat:
    chat = Chat(user_id=OWNER, codex_thread_id=THREAD)
    monkeypatch.setattr(bridge_module, "SessionLocal", _session)
    monkeypatch.setattr(bridge_module.chat_service, "get", AsyncMock(return_value=chat))
    monkeypatch.setattr(
        bridge_module.turn_service, "get_active_for_chat", AsyncMock(return_value=None)
    )
    return chat


@asynccontextmanager
async def _session() -> AsyncIterator[None]:
    yield None


def _user(role: UserRole = UserRole.USER, user_id: int = OWNER) -> User:
    return User(id=user_id, role=role)


@pytest.mark.usefixtures("chat")
async def test_a_thread_call_goes_to_the_thread_of_the_users_own_chat() -> None:
    sidecar = _Sidecar({"thread/goal/get": {"goal": None}})

    answer = await CodexBridge(sidecar.open).call(
        _user(), BridgeMethod.THREAD_GOAL_GET, {"threadId": "someone-elses"}, chat_id=1
    )

    assert answer == {"goal": None}
    assert sidecar.calls[-1] == ("thread/goal/get", {"threadId": THREAD})
    assert sidecar.opened_as_admin == [False]


@pytest.mark.usefixtures("chat")
async def test_the_chats_thread_is_loaded_before_a_thread_call() -> None:
    sidecar = _Sidecar({})

    await CodexBridge(sidecar.open).call(_user(), BridgeMethod.THREAD_GOAL_GET, {}, chat_id=1)

    assert sidecar.loaded == [THREAD]
    assert [method for method, _ in sidecar.calls] == ["thread/goal/get"]


@pytest.mark.usefixtures("chat")
async def test_another_users_chat_is_not_reachable() -> None:
    sidecar = _Sidecar({})

    with pytest.raises(BridgeChatMissing):
        await CodexBridge(sidecar.open).call(
            _user(user_id=OWNER + 1), BridgeMethod.THREAD_GOAL_GET, {}, chat_id=1
        )

    assert sidecar.calls == []


async def test_a_chat_without_a_thread_has_nothing_to_call(chat: Chat) -> None:
    chat.codex_thread_id = None

    with pytest.raises(BridgeChatMissing):
        await CodexBridge(_Sidecar({}).open).call(
            _user(), BridgeMethod.THREAD_GOAL_GET, {}, chat_id=1
        )


@pytest.mark.usefixtures("chat")
async def test_a_thread_is_not_compacted_under_a_running_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bridge_module.turn_service, "get_active_for_chat", AsyncMock(return_value=object())
    )
    sidecar = _Sidecar({})

    with pytest.raises(BridgeBusy):
        await CodexBridge(sidecar.open).call(
            _user(), BridgeMethod.THREAD_COMPACT_START, {}, chat_id=1
        )

    assert sidecar.calls == []


@pytest.mark.usefixtures("chat")
async def test_an_unsandboxed_shell_in_the_users_own_chat_is_the_administrators() -> None:
    sidecar = _Sidecar({})
    bridge = CodexBridge(sidecar.open)
    command = {"command": "id"}

    with pytest.raises(BridgeDenied):
        await bridge.call(_user(), BridgeMethod.THREAD_SHELL_COMMAND, command, chat_id=1)
    assert sidecar.calls == []

    await bridge.call(_user(UserRole.ADMIN), BridgeMethod.THREAD_SHELL_COMMAND, command, chat_id=1)
    assert sidecar.calls[-1] == ("thread/shellCommand", {**command, "threadId": THREAD})


def test_setting_a_goal_is_not_passed_through() -> None:
    assert "thread/goal/set" not in set(BridgeMethod)


async def test_account_wide_calls_are_the_administrators() -> None:
    sidecar = _Sidecar({"server/diagnostics": {"gauges": []}})
    bridge = CodexBridge(sidecar.open)

    with pytest.raises(BridgeDenied):
        await bridge.call(_user(), BridgeMethod.SERVER_DIAGNOSTICS, {})
    assert sidecar.calls == []

    answer = await bridge.call(_user(UserRole.ADMIN), BridgeMethod.SERVER_DIAGNOSTICS, {})
    assert answer == {"gauges": []}
    assert sidecar.opened_as_admin == [True]


async def test_an_answer_too_large_to_pass_on_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "CODEX_BRIDGE_MAX_ANSWER_BYTES", 16)
    sidecar = _Sidecar({"plugin/list": {"marketplaces": ["x" * 64]}})

    with pytest.raises(BridgeAnswerTooLarge):
        await CodexBridge(sidecar.open).call(_user(UserRole.ADMIN), BridgeMethod.PLUGIN_LIST, {})
