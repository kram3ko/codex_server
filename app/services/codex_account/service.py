"""Which account each Codex sidecar works under, and signing it in or out.

Sign-in uses a device code: Codex gives a link and a short code, the admin
confirms them in any browser, and Codex finishes on its own. The connection
that asked must stay open until then, so a watch holds it in the background.
"""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from enum import StrEnum

import structlog
import websockets
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from app.services.codex.client import CodexClient
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError

log = structlog.get_logger(__name__)

type ClientOpener = Callable[[bool], AbstractAsyncContextManager[CodexClient]]
# Another account brings its own limits; whatever was known of the old one goes.
type AccountChanged = Callable[[SidecarName], Awaitable[None]]

_DEVICE_CODE = "chatgptDeviceCode"
CODEX_ERRORS = (
    AppServerError,
    ValidationError,
    websockets.WebSocketException,
    OSError,
    TimeoutError,
)


class AccountMethod(StrEnum):
    READ = "account/read"
    LOGIN_START = "account/login/start"
    LOGIN_CANCEL = "account/login/cancel"
    LOGOUT = "account/logout"
    LOGIN_COMPLETED = "account/login/completed"


class CodexAccount(BaseModel):
    model_config = ConfigDict(frozen=True)

    sidecar: SidecarName
    signed_in: bool
    kind: str | None = Field(default=None, description="`chatgpt`, `apiKey` and the like.")
    email: str | None = None
    plan: str | None = None


class DeviceLogin(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="ignore", alias_generator=to_camel, populate_by_name=True
    )

    login_id: str
    verification_url: str
    user_code: str


class _AccountIn(BaseModel):
    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)

    type: str
    email: str | None = None
    plan_type: str | None = None


class _AccountAnswer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    account: _AccountIn | None = None


class CodexAccounts:
    def __init__(
        self, open_client: ClientOpener, login_seconds: int, changed: AccountChanged
    ) -> None:
        self._open_client = open_client
        self._login_seconds = login_seconds
        self._changed = changed
        self._watches: dict[SidecarName, asyncio.Task[None]] = {}

    async def read(self, sidecar: SidecarName) -> CodexAccount:
        async with self._open(sidecar) as client:
            answer = _AccountAnswer.model_validate(await client.call(AccountMethod.READ, {}))
        account = answer.account
        if account is None:
            return CodexAccount(sidecar=sidecar, signed_in=False)
        return CodexAccount(
            sidecar=sidecar,
            signed_in=True,
            kind=account.type,
            email=account.email,
            plan=account.plan_type,
        )

    async def start_login(self, sidecar: SidecarName) -> DeviceLogin:
        """A link and a code to confirm; Codex signs in once they are."""
        previous = self._watches.pop(sidecar, None)
        if previous is not None:
            previous.cancel()
        started: asyncio.Future[DeviceLogin] = asyncio.get_running_loop().create_future()
        watch = asyncio.create_task(self._watch(sidecar, started), name=f"codex-login-{sidecar}")
        self._watches[sidecar] = watch
        watch.add_done_callback(lambda done: self._forget(sidecar, done))
        return await started

    async def cancel_login(self, sidecar: SidecarName, login_id: str) -> None:
        async with self._open(sidecar) as client:
            await client.call(AccountMethod.LOGIN_CANCEL, {"loginId": login_id})

    async def logout(self, sidecar: SidecarName) -> None:
        async with self._open(sidecar) as client:
            await client.call(AccountMethod.LOGOUT, {})
        await self._changed(sidecar)

    async def _watch(self, sidecar: SidecarName, started: asyncio.Future[DeviceLogin]) -> None:
        try:
            async with self._open(sidecar) as client:
                answer = await client.call(AccountMethod.LOGIN_START, {"type": _DEVICE_CODE})
                login = DeviceLogin.model_validate(answer)
                started.set_result(login)
                success = await self._completion(client, login.login_id)
        except CODEX_ERRORS as exc:
            if not started.done():
                started.set_exception(exc)
            else:
                log.warning("codex_login_watch_failed", sidecar=sidecar, error=str(exc))
            return
        finally:
            if not started.done():
                started.cancel()
        log.info("codex_login_finished", sidecar=sidecar, success=success)
        if success:
            await self._changed(sidecar)

    async def _completion(self, client: CodexClient, login_id: str) -> bool:
        try:
            async with asyncio.timeout(self._login_seconds):
                async for note in client.notifications():
                    if (
                        note.method == AccountMethod.LOGIN_COMPLETED
                        and note.params.get("loginId") == login_id
                    ):
                        return bool(note.params.get("success"))
        except TimeoutError:
            await client.call(AccountMethod.LOGIN_CANCEL, {"loginId": login_id})
        return False

    def _forget(self, sidecar: SidecarName, done: asyncio.Task[None]) -> None:
        if self._watches.get(sidecar) is done:
            del self._watches[sidecar]

    def _open(self, sidecar: SidecarName) -> AbstractAsyncContextManager[CodexClient]:
        return self._open_client(sidecar is SidecarName.ADMIN)
