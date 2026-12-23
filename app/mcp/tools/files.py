from fastmcp.exceptions import ToolError
from pydantic import BaseModel

from app.config import settings
from app.db.base import SessionLocal
from app.mcp.authz import require_identity
from app.mcp.core import tools
from app.services.uploads.default import upload_service
from app.services.uploads.delivery import FileRef, available_key, begin_transfer, share


class FileDelivery(BaseModel):
    upload_id: int
    filename: str


async def _ref(upload_id: int) -> FileRef:
    who = await require_identity()
    return FileRef(user_id=who.user_id, chat_id=who.chat_id, upload_id=upload_id)


@tools.tool(name="prepare_file")
async def prepare_file(filename: str) -> str:
    """Stage a new generated file. Pass its basename. Run the returned command
    with the local path substituted, then call send_file with the returned upload_id.
    Never show the upload command or ticket to the user."""
    who = await require_identity()
    try:
        token = await begin_transfer(who.user_id, who.chat_id, filename)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return (
        f"curl -fsS -H 'X-File-Ticket: {token}' --upload-file '<LOCAL_PATH>' "
        "http://codex-server:8000/internal/file-transfer"
    )


@tools.tool(name="list_files")
async def list_files() -> list[FileDelivery]:
    """Find recent upload IDs by filename in this chat only."""
    who = await require_identity()
    async with SessionLocal() as db:
        rows = await upload_service.list(db, user_id=who.user_id, chat_id=who.chat_id)
        return [FileDelivery(upload_id=row.id, filename=row.filename) for row in rows]


@tools.tool(name="send_file")
async def send_file(upload_id: int) -> FileDelivery:
    """Attach an uploaded file to this reply. Use prepare_file first for a new file.
    Do not output a sandbox URL or repeat the attachment in Markdown."""
    ref = await _ref(upload_id)
    upload = await ref.resolve()
    if not upload or not await available_key(upload):
        raise ToolError("File unavailable in this chat")
    return FileDelivery(upload_id=upload.id, filename=upload.filename)


@tools.tool(name="file_link")
async def file_link(upload_id: int) -> dict[str, str | int]:
    """Only on explicit request for a shareable link. Anyone with the URL can
    download until expiry. Return the exact URL and expiry to the user."""
    ref = await _ref(upload_id)
    try:
        return {"url": await share(ref), "expires_in_seconds": settings.FILE_LINK_TTL_SECONDS}
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
