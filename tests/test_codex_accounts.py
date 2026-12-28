"""`CodexAccounts`: reading a sidecar's account, device-code sign-in and sign-out."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.services.codex.client import CodexClient
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError, Notification
from app.services.codex_account.service import (
    CodexAccount,
    CodexAccounts,
    DeviceLogin,
    SignInStatus,
)

_STARTED = {
    "type": "chatgptDeviceCode",
    "loginId": "login-1",
    "verificationUrl": "https://auth.openai.com/codex/device",
    "userCode": "RVWY-WIA23",
}


class _Redis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.published: list[tuple[str, str]] = []

    async def set(self, key: str, value: str, ex: int) -> None:
        self.values[key] = str(value)

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def publish(self, channel: str, payload: str) -> None:
        self.published.append((channel, str(payload)))


class _Parts:
    def __init__(self, notes: list[Notification] | None = None, login_seconds: int = 60) -> None:
        self.client = create_autospec(CodexClient, instance=True)
        self.client.call.side_effect = self._answer
        self.answers: dict[str, Any] = {"account/login/start": _STARTED}
        self.notes = notes or []
        self.client.notifications.side_effect = self._notifications
        self.opened_as: list[bool] = []
        self.signed_in = AsyncMock()
        self.signed_out = AsyncMock()
        self.redis = _Redis()
        self.accounts = CodexAccounts(
            self._open, lambda: self.redis, login_seconds, self.signed_in, self.signed_out
        )

    async def _answer(self, method: str, _params: dict[str, Any]) -> Any:
        answer = self.answers.get(method, {})
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def _notifications(self) -> AsyncIterator[Notification]:
        for note in self.notes:
            yield note
        await asyncio.Event().wait()

    @asynccontextmanager
    async def _open(self, is_admin: bool):
        self.opened_as.append(is_admin)
        yield self.client

    async def settle(self) -> None:
        for _ in range(5):
            await asyncio.sleep(0)


def _completed(login_id: str, success: bool) -> Notification:
    return Notification(
        method="account/login/completed", params={"loginId": login_id, "success": success}
    )


async def test_a_signed_in_account_reads_with_its_email_and_plan() -> None:
    parts = _Parts()
    parts.answers["account/read"] = {
        "account": {"type": "chatgpt", "email": "me@example.com", "planType": "plus"},
        "requiresOpenaiAuth": True,
    }

    account = await parts.accounts.read(SidecarName.GUEST)

    assert account == CodexAccount(
        sidecar=SidecarName.GUEST,
        signed_in=True,
        kind="chatgpt",
        email="me@example.com",
        plan="plus",
    )
    assert parts.opened_as == [False]


async def test_no_account_reads_as_signed_out() -> None:
    parts = _Parts()
    parts.answers["account/read"] = {"account": None, "requiresOpenaiAuth": True}

    account = await parts.accounts.read(SidecarName.ADMIN)

    assert account == CodexAccount(sidecar=SidecarName.ADMIN, signed_in=False)


async def test_sign_in_gives_the_code_and_finishes_when_codex_says_so() -> None:
    parts = _Parts([_completed("other", True), _completed("login-1", True)])

    login = await parts.accounts.start_login(SidecarName.ADMIN)
    await parts.settle()

    assert login == DeviceLogin(
        login_id="login-1",
        verification_url="https://auth.openai.com/codex/device",
        user_code="RVWY-WIA23",
    )
    parts.signed_in.assert_awaited_once_with(SidecarName.ADMIN)
    assert await parts.accounts.sign_in_status("login-1") is SignInStatus.SUCCEEDED
    assert [status for _, status in parts.redis.published] == ["pending", "succeeded"]


async def test_a_sign_in_that_was_not_completed_changes_nothing() -> None:
    parts = _Parts([_completed("login-1", False)])

    await parts.accounts.start_login(SidecarName.ADMIN)
    await parts.settle()

    parts.signed_in.assert_not_awaited()
    assert await parts.accounts.sign_in_status("login-1") is SignInStatus.FAILED


async def test_a_sign_in_reads_as_pending_until_codex_answers() -> None:
    parts = _Parts()

    await parts.accounts.start_login(SidecarName.ADMIN)
    await parts.settle()

    assert await parts.accounts.sign_in_status("login-1") is SignInStatus.PENDING
    assert await parts.accounts.sign_in_status("unknown") is SignInStatus.FAILED


async def test_a_code_nobody_confirmed_in_time_is_cancelled() -> None:
    parts = _Parts(login_seconds=0)

    await parts.accounts.start_login(SidecarName.ADMIN)
    await parts.settle()

    parts.client.call.assert_any_await("account/login/cancel", {"loginId": "login-1"})
    parts.signed_in.assert_not_awaited()


async def test_a_refused_sign_in_reaches_the_caller() -> None:
    parts = _Parts()
    parts.answers["account/login/start"] = AppServerError(-32600, "device code login disabled")

    with pytest.raises(AppServerError):
        await parts.accounts.start_login(SidecarName.ADMIN)


async def test_sign_out_and_cancel_go_to_the_chosen_codex() -> None:
    parts = _Parts()

    await parts.accounts.logout(SidecarName.GUEST)
    await parts.accounts.cancel_login(SidecarName.ADMIN, "login-1")

    parts.client.call.assert_any_await("account/logout", {})
    parts.client.call.assert_any_await("account/login/cancel", {"loginId": "login-1"})
    assert parts.opened_as == [False, True]
    # Signing out drops what was known of the old account, its spent limit too.
    parts.signed_out.assert_awaited_once_with(SidecarName.GUEST)
    parts.signed_in.assert_not_awaited()
