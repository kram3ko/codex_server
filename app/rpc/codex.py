"""CodexService — model catalog + per-user preferences."""

from collections.abc import AsyncIterator
from typing import override

import structlog
import websockets
from connectrpc.code import Code
from connectrpc.errors import ConnectError
from connectrpc.request import RequestContext
from google.protobuf import json_format
from google.protobuf.struct_pb2 import Value
from redis.exceptions import RedisError

from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import codex_pb2, common_pb2
from app.grpc_generated.codex.v1.codex_connect import CodexService as CodexProtocol
from app.http_runtime import draining
from app.models import UserRole
from app.rpc._auth import require_admin, require_user
from app.services.codex.sidecar import SidecarName
from app.services.codex.transport import AppServerError
from app.services.codex_account.default import codex_accounts
from app.services.codex_account.service import CODEX_ERRORS, CodexAccount, SignInStatus
from app.services.codex_bridge.catalog import BridgeMethod
from app.services.codex_bridge.default import codex_bridge
from app.services.codex_bridge.service import (
    BridgeAnswerTooLarge,
    BridgeBusy,
    BridgeChatMissing,
    BridgeDenied,
)
from app.services.codex_prefs.default import codex_prefs_service
from app.services.codex_prefs.schemas import CodexModel, CodexPreferences
from app.services.codex_prefs.service import (
    UnknownModelError,
    UnsupportedReasoningEffortError,
)
from app.services.codex_usage.default import usage_limits

log = structlog.get_logger(__name__)

_DRAIN_CHECK_SECONDS = 1.0
_SIDECAR_ERRORS = (AppServerError, websockets.WebSocketException, OSError, TimeoutError)


def _sidecar_for(role: UserRole) -> SidecarName:
    return SidecarName.ADMIN if role == UserRole.ADMIN else SidecarName.GUEST


def _sidecar_named(name: str) -> SidecarName:
    try:
        return SidecarName(name)
    except ValueError as exc:
        raise ConnectError(Code.INVALID_ARGUMENT, "unknown Codex instance") from exc


async def _seen_signed_in(sidecar: SidecarName) -> None:
    """An account signed in elsewhere (say, in the CLI) lets held messages go too."""
    try:
        await usage_limits.mark_signed_in(sidecar)
    except RedisError as exc:
        log.warning("codex_signed_in_mark_failed", sidecar=sidecar, error=str(exc))


def _account_to_pb(account: CodexAccount) -> codex_pb2.CodexAccount:
    msg = codex_pb2.CodexAccount(
        sidecar=account.sidecar, signed_in=account.signed_in, reachable=True
    )
    if account.kind is not None:
        msg.kind = account.kind
    if account.email is not None:
        msg.email = account.email
    if account.plan is not None:
        msg.plan = account.plan
    return msg


def _model_to_pb(m: CodexModel) -> codex_pb2.CodexModel:
    return codex_pb2.CodexModel(
        id=m.id,
        display_name=m.display_name,
        description=m.description,
        is_default=m.is_default,
        default_reasoning_effort=m.default_reasoning_effort,
        supported_reasoning_efforts=[
            codex_pb2.ReasoningEffortOption(value=o.value, description=o.description)
            for o in m.supported_reasoning_efforts
        ],
    )


def _prefs_to_pb(p: CodexPreferences) -> codex_pb2.CodexPreferences:
    msg = codex_pb2.CodexPreferences()
    if p.model is not None:
        msg.model = p.model
    if p.reasoning_effort is not None:
        msg.reasoning_effort = p.reasoning_effort
    return msg


class CodexRPC(CodexProtocol):
    @override
    async def list_models(
        self,
        request: codex_pb2.ListModelsRequest,
        ctx: RequestContext,
    ) -> codex_pb2.ListModelsResponse:
        del request
        user = await require_user(ctx)
        try:
            models = await codex_prefs_service.list_models(_sidecar_for(user.role))
        except _SIDECAR_ERRORS as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
        return codex_pb2.ListModelsResponse(
            models=[_model_to_pb(m) for m in models],
            fallback_reasoning_effort=codex_prefs_service.fallback_reasoning_effort() or "",
        )

    @override
    async def get_preferences(
        self,
        request: codex_pb2.GetPreferencesRequest,
        ctx: RequestContext,
    ) -> codex_pb2.CodexPreferences:
        del request
        user = await require_user(ctx)
        async with SessionLocal() as db:
            prefs = await codex_prefs_service.get(db, user.id)
        return _prefs_to_pb(prefs)

    @override
    async def update_preferences(
        self,
        request: codex_pb2.UpdatePreferencesRequest,
        ctx: RequestContext,
    ) -> codex_pb2.CodexPreferences:
        user = await require_user(ctx)
        prefs = CodexPreferences(
            model=request.model.strip() or None if request.HasField("model") else None,
            reasoning_effort=(
                request.reasoning_effort.strip() or None
                if request.HasField("reasoning_effort")
                else None
            ),
        )
        try:
            async with SessionLocal() as db:
                saved = await codex_prefs_service.update(
                    db, user.id, _sidecar_for(user.role), prefs
                )
                await db.commit()
        except (UnknownModelError, UnsupportedReasoningEffortError) as exc:
            raise ConnectError(Code.INVALID_ARGUMENT, str(exc)) from exc
        except _SIDECAR_ERRORS as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
        return _prefs_to_pb(saved)

    @override
    async def call(
        self,
        request: codex_pb2.CallRequest,
        ctx: RequestContext,
    ) -> codex_pb2.CallResponse:
        user = await require_user(ctx)
        try:
            method = BridgeMethod(request.method)
        except ValueError as exc:
            raise ConnectError(Code.INVALID_ARGUMENT, "unknown Codex method") from exc
        try:
            answer = await codex_bridge.call(
                user,
                method,
                json_format.MessageToDict(request.params),
                request.chat_id if request.HasField("chat_id") else None,
            )
        except BridgeDenied as exc:
            raise ConnectError(Code.PERMISSION_DENIED, str(exc)) from exc
        except BridgeChatMissing as exc:
            raise ConnectError(Code.NOT_FOUND, str(exc)) from exc
        except BridgeBusy as exc:
            raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
        except BridgeAnswerTooLarge as exc:
            raise ConnectError(Code.RESOURCE_EXHAUSTED, str(exc)) from exc
        except AppServerError as exc:
            raise ConnectError(Code.INVALID_ARGUMENT, str(exc)) from exc
        except _SIDECAR_ERRORS as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
        result = Value()
        json_format.ParseDict(answer, result)
        return codex_pb2.CallResponse(result=result)

    @override
    async def list_accounts(
        self,
        request: codex_pb2.ListAccountsRequest,
        ctx: RequestContext,
    ) -> codex_pb2.ListAccountsResponse:
        del request
        await require_admin(ctx)
        accounts: list[codex_pb2.CodexAccount] = []
        for sidecar in SidecarName:
            try:
                account = await codex_accounts.read(sidecar)
            except CODEX_ERRORS:
                accounts.append(codex_pb2.CodexAccount(sidecar=sidecar, reachable=False))
                continue
            if account.signed_in:
                await _seen_signed_in(sidecar)
            accounts.append(_account_to_pb(account))
        return codex_pb2.ListAccountsResponse(accounts=accounts)

    @override
    async def start_sign_in(
        self,
        request: codex_pb2.StartSignInRequest,
        ctx: RequestContext,
    ) -> codex_pb2.StartSignInResponse:
        await require_admin(ctx)
        try:
            login = await codex_accounts.start_login(_sidecar_named(request.sidecar))
        except AppServerError as exc:
            raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
        except CODEX_ERRORS as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
        return codex_pb2.StartSignInResponse(
            login_id=login.login_id,
            verification_url=login.verification_url,
            user_code=login.user_code,
        )

    @override
    async def watch_sign_in(
        self,
        request: codex_pb2.WatchSignInRequest,
        ctx: RequestContext,
    ) -> AsyncIterator[codex_pb2.SignInUpdate]:
        await require_admin(ctx)
        try:
            async with codex_accounts.listen_sign_in(request.login_id) as updates:
                status = await codex_accounts.sign_in_status(request.login_id)
                yield codex_pb2.SignInUpdate(status=status)
                while status is SignInStatus.PENDING and not draining.is_set():
                    # Short waits only so a server shutting down ends the stream.
                    payload = await updates.next(_DRAIN_CHECK_SECONDS)
                    if payload is not None:
                        status = SignInStatus(payload)
                        yield codex_pb2.SignInUpdate(status=status)
        except RedisError as exc:
            raise ConnectError(Code.UNAVAILABLE, f"cache unavailable: {exc}") from exc

    @override
    async def cancel_sign_in(
        self,
        request: codex_pb2.CancelSignInRequest,
        ctx: RequestContext,
    ) -> common_pb2.Empty:
        await require_admin(ctx)
        try:
            await codex_accounts.cancel_login(_sidecar_named(request.sidecar), request.login_id)
        except AppServerError as exc:
            raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
        except CODEX_ERRORS as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
        return common_pb2.Empty()

    @override
    async def sign_out(
        self,
        request: codex_pb2.SignOutRequest,
        ctx: RequestContext,
    ) -> codex_pb2.CodexAccount:
        await require_admin(ctx)
        sidecar = _sidecar_named(request.sidecar)
        try:
            await codex_accounts.logout(sidecar)
            return _account_to_pb(await codex_accounts.read(sidecar))
        except AppServerError as exc:
            raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
        except CODEX_ERRORS as exc:
            raise ConnectError(Code.UNAVAILABLE, f"sidecar unavailable: {exc}") from exc
