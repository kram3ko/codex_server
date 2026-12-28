"""Pinning, archiving, searching, branching and reverting web chats."""

from datetime import UTC, datetime

from connectrpc.code import Code
from connectrpc.errors import ConnectError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.models import Chat, ChatSource, User, UserRole
from app.rpc._mappers import chat_to_pb
from app.rpc.chat.guards import load_chat_owned, resolve_limit
from app.services.chat_branching.default import chat_branching
from app.services.chat_branching.service import (
    BranchBusy,
    BranchChatMissing,
    BranchError,
    BranchPointInvalid,
)
from app.services.chats.default import chat_service
from app.services.codex.transport import AppServerError
from app.services.projects.assign import ProjectsBusy
from app.services.projects.default import chat_projects, projects
from app.services.projects.service import UnknownProject
from app.services.turns.default import turn_service

_BRANCH_CODES: dict[type[BranchError], Code] = {
    BranchChatMissing: Code.NOT_FOUND,
    BranchBusy: Code.FAILED_PRECONDITION,
    BranchPointInvalid: Code.INVALID_ARGUMENT,
}


async def set_pinned(user: User, chat_id: int, pinned: bool) -> chat_pb2.Chat:
    async with SessionLocal() as db:
        chat = await load_chat_owned(db, chat_id, user.id, expected_source=ChatSource.WEB)
        chat.pinned_at = datetime.now(UTC) if pinned else None
        return await _saved(db, chat)


async def set_archived(user: User, chat_id: int, archived: bool) -> chat_pb2.Chat:
    async with SessionLocal() as db:
        chat = await load_chat_owned(db, chat_id, user.id, expected_source=ChatSource.WEB)
        chat.archived_at = datetime.now(UTC) if archived else None
        # An archived chat leaves the pinned group too.
        if archived:
            chat.pinned_at = None
        return await _saved(db, chat)


async def list_projects(user: User) -> chat_pb2.ListProjectsResponse:
    _require_admin(user)
    try:
        names = await projects.list()
    except AppServerError as exc:
        raise ConnectError(Code.UNAVAILABLE, str(exc)) from exc
    return chat_pb2.ListProjectsResponse(projects=names)


async def set_project(
    user: User, chat_id: int, project: str | None, related: list[str]
) -> chat_pb2.Chat:
    _require_admin(user)
    async with SessionLocal() as db:
        await load_chat_owned(db, chat_id, user.id, expected_source=ChatSource.WEB)
    try:
        await chat_projects.assign(chat_id, user.id, project, related)
    except UnknownProject as exc:
        raise ConnectError(Code.INVALID_ARGUMENT, str(exc)) from exc
    except ProjectsBusy as exc:
        raise ConnectError(Code.FAILED_PRECONDITION, str(exc)) from exc
    except AppServerError as exc:
        raise ConnectError(Code.UNAVAILABLE, str(exc)) from exc
    async with SessionLocal() as db:
        chat = await load_chat_owned(db, chat_id, user.id, expected_source=ChatSource.WEB)
        return await _saved(db, chat)


async def search(user: User, request: chat_pb2.SearchChatsRequest) -> chat_pb2.SearchChatsResponse:
    query = request.query.strip()
    if not query:
        return chat_pb2.SearchChatsResponse()
    async with SessionLocal() as db:
        hits = await chat_service.search(
            db,
            user.id,
            query,
            source=ChatSource.WEB,
            limit=resolve_limit(request.pagination),
        )
    return chat_pb2.SearchChatsResponse(
        hits=[
            chat_pb2.ChatSearchHit(
                chat=chat_to_pb(hit.chat), message_id=hit.message_id, snippet=hit.snippet
            )
            for hit in hits
        ]
    )


async def fork(user: User, chat_id: int, message_id: int) -> chat_pb2.Chat:
    try:
        branch = await chat_branching.fork(user, chat_id, message_id)
    except BranchError as exc:
        raise ConnectError(_BRANCH_CODES[type(exc)], str(exc)) from exc
    except AppServerError as exc:
        raise ConnectError(Code.UNAVAILABLE, f"Codex refused the branch: {exc}") from exc
    return chat_to_pb(branch)


async def revert(user: User, chat_id: int, message_id: int) -> chat_pb2.RevertChatResponse:
    try:
        reverted = await chat_branching.revert(user, chat_id, message_id)
    except BranchError as exc:
        raise ConnectError(_BRANCH_CODES[type(exc)], str(exc)) from exc
    except AppServerError as exc:
        raise ConnectError(Code.UNAVAILABLE, f"Codex refused to go back: {exc}") from exc
    return chat_pb2.RevertChatResponse(
        text=reverted.text,
        upload_ids=reverted.upload_ids,
        audio_upload_ids=reverted.audio_upload_ids,
    )


def _require_admin(user: User) -> None:
    if user.role is not UserRole.ADMIN:
        raise ConnectError(Code.PERMISSION_DENIED, "projects are for admins")


async def _saved(db: AsyncSession, chat: Chat) -> chat_pb2.Chat:
    await db.commit()
    await db.refresh(chat)
    active = await turn_service.get_active_for_chat(db, chat.id)
    return chat_to_pb(chat, active_turn_id=active.id if active else None)
